# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2025       Nick Hall
# Copyright (C) 2025-2026  Gabriel Rios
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
"""
session/auth bits for FamilySearch
handles env/profile setup, oauth, and the small request wrappers for the rest of gen.fs

useful env vars:
- GRAMPS_FS_DEBUG turns on debug logging
- GRAMPS_FS_ENV picks beta or prod
- GRAMPS_FS_AUTH_METHOD picks auto/webkit/loopback/manual
- GRAMPS_FS_AUTH_PROVIDER picks direct or foundation
- GRAMPS_FS_LISTENER_TIMEOUT controls the callback wait time
- GRAMPS_FS_BETA_APP_KEY / GRAMPS_FS_PROD_APP_KEY override app keys
- GRAMPS_FS_BETA_REDIRECT / GRAMPS_FS_PROD_REDIRECT override redirects
- GRAMPS_FS_FOUNDATION_BASE_URL points at the middleware base URL
- GRAMPS_FS_FOUNDATION_ACCESS_CODE supplies the per-user middleware key
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import math
import secrets
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse, urlunparse
from weakref import WeakSet

import certifi
import requests

from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.constfunc import win
from gramps.gen.errors import ValidationError
from gramps.gen.fs.policy import require_website_writes, website_mutation
from gramps.gen.fs import lifecycle
from gramps.gen.fs.credentials import (
    configuration_identity,
    endpoint_identity,
    resolve_access_code,
)
from gramps.gen.types import PersonHandle

LOG = logging.getLogger(__name__)
_ = glocale.translation.gettext
_DEBUG_LOGGING_CONFIGURED = False

GLOBAL_SESSION: "Session | None" = None
SESSION: "Session | None" = None
_LIVE_SESSIONS: WeakSet["Session"] = WeakSet()

DEFAULT_LOOPBACK_REDIRECT = "http://127.0.0.1:57938/familysearch-auth"
_AUTH_TIMEOUT = (5, 15)
_API_TIMEOUT = (5, 30)


def _debug_enabled() -> bool:
    val = os.environ.get("GRAMPS_FS_DEBUG", "").strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    try:
        return bool(config.get("familysearch.debug"))
    except Exception:
        return False


def _configure_debug_logging() -> None:
    global _DEBUG_LOGGING_CONFIGURED

    if _DEBUG_LOGGING_CONFIGURED or not _debug_enabled():
        return

    LOG.setLevel(logging.DEBUG)
    if not LOG.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler(stream=sys.stderr)
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter("[FS DEBUG %(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        LOG.addHandler(handler)
        LOG.propagate = False

    _DEBUG_LOGGING_CONFIGURED = True


class FSException(Exception):
    pass


class FSPermission(Exception):
    pass


# -------------------------------------------------------------------------
# AccountIdentity
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class AccountIdentity:
    """Minimal authenticated user metadata, distinct from genealogy person IDs."""

    issuer: str
    identifier: str
    label: str

    @classmethod
    def from_current_user(cls, payload: Any, issuer: str) -> AccountIdentity | None:
        """Read the single User in FamilySearch's current-user response."""
        # FamilySearch's SDK defines User.id separately from personId and
        # treeUserId (the contributor/agent). Do not infer identity from either.
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, list) or len(users) != 1:
            return None
        user = users[0]
        identifier = user.get("id") if isinstance(user, dict) else None
        if (
            not isinstance(identifier, str)
            or not identifier.strip()
            or len(identifier) > 512
            or not identifier.isprintable()
        ):
            return None
        label = ""
        for key in ("displayName", "contactName", "fullName"):
            value = user.get(key)
            if (
                isinstance(value, str)
                and value.strip()
                and len(value) <= 256
                and value.isprintable()
            ):
                label = value.strip()
                break
        return cls(issuer.rstrip("/"), identifier.strip(), label)


# -------------------------------------------------------------------------
# LogoutRequest
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class LogoutRequest:
    """A detached revocation request with no access to a later login session."""

    url: str
    payload: dict[str, str]
    headers: dict[str, str]
    verify: Any

    def revoke(self) -> bool:
        """Bound server revocation without logging credentials or mutating the UI."""
        try:
            response = requests.post(
                self.url,
                json=self.payload,
                headers=self.headers,
                verify=self.verify,
                timeout=(5, 15),
                allow_redirects=False,
            )
            return 200 <= response.status_code < 300
        except requests.RequestException:
            return False


def _dbg(msg: str) -> None:
    if not _debug_enabled():
        return
    _configure_debug_logging()
    LOG.debug(msg)


def _auth_response(response: requests.Response, login_id: str = "") -> dict[str, Any]:
    """Reject unsuccessful, ambiguous or malformed grants before updating a session."""
    if not 200 <= response.status_code < 300:
        return {}
    payload = response.json()
    if (
        not isinstance(payload, dict)
        or "error" in payload
        or "error_description" in payload
    ):
        return {}
    for key in (
        "access_token",
        "refresh_token",
        "id_token",
        "foundation_session_token",
        "login_id",
    ):
        value = payload.get(key)
        if value is None:
            continue
        if (
            not isinstance(value, str)
            or not value.isascii()
            or not value.isprintable()
            or " " in value
        ):
            return {}
    if login_id and payload.get("login_id", login_id) != login_id:
        return {}
    return payload


def _cfg_get(key: str, default: Any = None) -> Any:
    try:
        return config.get(key)
    except Exception:
        return default


def _cfg_set(key: str, value: Any) -> None:
    try:
        config.set(key, value)
    except Exception:
        return


def _is_loopback_redirect(uri: str) -> bool:
    try:
        p = urlparse(uri)
        return p.hostname in ("127.0.0.1", "localhost")
    except Exception:
        return False


def _extract_redirect_params_from_text(text: str) -> dict[str, str]:
    """Pull oauth response params from pasted text or a full redirect URL."""
    text = (text or "").strip()
    if not text:
        return {}
    if text.lower().startswith(("http://", "https://")):
        try:
            qs = parse_qs(urlparse(text).query, keep_blank_values=True)
            if any(len(qs.get(key, ())) > 1 for key in ("code", "state")):
                return {}
            return {k: (v[0] if v else "").strip() for k, v in qs.items()}
        except Exception:
            return {}
    return {"code": text}


def _extract_code_from_text(text: str) -> str:
    """Pull the auth code out of pasted text or a full redirect URL."""
    return (_extract_redirect_params_from_text(text).get("code", "") or "").strip()


def _urlsafe_b64_no_padding(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _generate_pkce_verifier() -> str:
    return secrets.token_urlsafe(64)


def _generate_pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _urlsafe_b64_no_padding(digest)


class FamilySearchSession:
    """Small context holder the GUI can bind state onto"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Start without any native tree or active person."""
        self._dbstate: Any = None
        self._uistate: Any = None
        self._track: Any = None
        self._last_person_handle: PersonHandle | None = None

    def bind_context(
        self,
        dbstate: Any = None,
        uistate: Any = None,
        track: Any = None,
        person_handle: PersonHandle | None = None,
    ) -> None:
        """Keep native context and cached provider data on the same tree."""
        if dbstate is not None:
            self._dbstate = dbstate
            lifecycle.watch_database(dbstate)
            lifecycle.bind_context(self, dbstate.db)
        if uistate is not None:
            self._uistate = uistate
        if track is not None:
            self._track = track
        elif uistate is not None:
            self._track = getattr(uistate, "track", None) or getattr(
                uistate, "_track", None
            )
        if person_handle:
            self._last_person_handle = person_handle


class NullStatusIndicator:
    """status indicator for the core sesh layer"""

    def __init__(self) -> None:
        """Initialise the headless connection status."""
        self.state = "DISCONNECTED"
        self.detail = ""
        self.http: int | None = None

    def create_widget(self) -> None:
        """Return no widget in a headless session."""
        return None

    def show_window(self, parent: object = None) -> None:
        """Leave presentation to GUI sessions."""
        return None

    def set(self, state: str, detail: str = "", http: int | None = None) -> None:
        """Remember the current connection state."""
        self.state = state
        self.detail = detail or ""
        self.http = http


class Listener(threading.Thread):
    """listener for oauth redirects."""

    def __init__(self, host: str, port: int, expected_path: str, timeout_s: int = 300):
        super().__init__(daemon=True)
        self.host = host
        self.port = port
        self.expected_path = expected_path or "/"
        self.timeout_s = timeout_s
        self.result: dict[str, str] = {}
        self.error: str | None = None

    def run(self) -> None:
        """Accept a bounded callback on the configured loopback path only."""
        try:
            _dbg("OAuth listener starting")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((self.host, self.port))
                s.listen(5)
                s.settimeout(self.timeout_s)

                try:
                    conn, _address = s.accept()
                except socket.timeout:
                    raise TimeoutError(
                        f"Callback not received within {self.timeout_s}s"
                    )

                with conn:
                    conn.settimeout(min(5, self.timeout_s))
                    raw = conn.recv(8192)
                    text = raw.decode("utf-8", errors="replace")
                    first_line = text.splitlines()[0] if text else ""

                    parts = first_line.split(" ")
                    req_path = parts[1] if len(parts) >= 2 else ""
                    path_only = req_path.split("?", 1)[0] if req_path else ""
                    query = req_path.split("?", 1)[1] if "?" in req_path else ""

                    qs = parse_qs(query, keep_blank_values=True)
                    if (
                        len(parts) != 3
                        or parts[0] != "GET"
                        or path_only != self.expected_path
                        or any(len(qs.get(key, ())) > 1 for key in ("state", "code"))
                    ):
                        self.error = "Invalid OAuth callback"
                        conn.sendall(
                            b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n"
                        )
                        return
                    self.result = {k: (v[0] if v else "") for k, v in qs.items()}
                    _dbg("Listener received OAuth callback parameters")

                    if "error" in self.result or "error_description" in self.result:
                        msg = (
                            "Access denied or error returned. You can close this tab.\n"
                        )
                    else:
                        msg = _("Success! You can now return to Gramps.\n")

                    response = msg.encode("utf-8")
                    conn.sendall(b"HTTP/1.1 200 OK\r\n")
                    conn.sendall(f"Content-Length: {len(response)}\r\n".encode("utf-8"))
                    conn.sendall(b"Content-Type: text/plain\r\n\r\n")
                    conn.sendall(response)
        except Exception as e:
            self.error = f"OAuth listener failed: {type(e).__name__}"
            _dbg(f"Listener exception: {self.error}")


AUTH_AUTO = "auto"
AUTH_WEBKIT = "webkit"
AUTH_LOOPBACK = "loopback"
AUTH_MANUAL = "manual"

AUTH_PROVIDER_DIRECT = "direct"
AUTH_PROVIDER_FOUNDATION = "foundation"

ENV_BETA = "beta"
ENV_PROD = "prod"


@dataclass(frozen=True, repr=False)
class EnvProfile:

    env: str
    fs_url: str
    ident_url: str
    api_url: str
    web_url: str
    app_key: str
    redirect: str


def _normalize_auth_provider(value: str) -> str:
    value = (value or AUTH_PROVIDER_DIRECT).strip().lower()
    if value == AUTH_PROVIDER_FOUNDATION:
        return AUTH_PROVIDER_FOUNDATION
    return AUTH_PROVIDER_DIRECT


def _normalize_base_url(value: str) -> str:
    return (value or "").strip().rstrip("/")


class Session(requests.Session, FamilySearchSession):
    """Main FamilySearch session used by the core layer"""

    _shared: ClassVar["Session | None"] = None
    _last_instance: ClassVar["Session | None"] = None

    status_indicator: Any
    _status_state: str
    _status_detail: str
    _status_http: int | None
    _tools_window_shown: bool
    _auth_win: Any
    listener: Listener | None

    def bind_context(
        self,
        dbstate: Any = None,
        uistate: Any = None,
        track: Any = None,
        person_handle: PersonHandle | None = None,
    ) -> None:
        """Bind native context and invalidate provider caches on tree changes."""
        FamilySearchSession.bind_context(self, dbstate, uistate, track, person_handle)

    def __init__(self, server: int = 0, app_key: str = "", redirect: str = ""):
        super().__init__()
        FamilySearchSession.__init__(self)

        self.verify = certifi.where()
        try:
            self.max_redirects = 10
        except Exception:
            pass

        self._legacy_server = int(server or 0)
        self._legacy_app_key = (app_key or "").strip()
        self._legacy_redirect = (redirect or "").strip()

        self.access_token: str | None = None
        self.account_identity: AccountIdentity | None = None
        self._account_probe_active = False
        self._account_probe_refreshed = False
        self.authorization_epoch = 0
        self._credentials_invalidated = False
        self.refresh_token: str | None = None
        self.id_token: str | None = None
        self.foundation_base_url: str = _normalize_base_url(
            os.environ.get("GRAMPS_FS_FOUNDATION_BASE_URL", "").strip()
            or str(_cfg_get("familysearch.middleware.base-url", "") or "").strip()
        )
        self.foundation_access_code: str = resolve_access_code().value
        self.configuration_identity = configuration_identity()
        self.foundation_session_token: str = ""
        self.foundation_login_id: str = ""
        self._foundation_auth_payload: dict[str, Any] | None = None
        self.connected: bool = False
        self.last_probe_http: int | None = None
        self.last_probe_detail: str = ""
        self.username: str = ""
        self._oauth_code: str = ""
        self._oauth_error: str = ""
        self._oauth_state: str = ""
        self._pkce_verifier: str = ""
        self._pkce_challenge: str = ""

        self.oauth_scope: str = (
            os.environ.get("GRAMPS_FS_OAUTH_SCOPE", "").strip()
            or str(_cfg_get("familysearch.scope", "") or "").strip()
            or "profile email qualifies_for_affiliate_account country"
        )
        self.listen_timeout: int = int(
            os.environ.get("GRAMPS_FS_LISTENER_TIMEOUT", "300") or "300"
        )
        self.auth_provider: str = _normalize_auth_provider(
            os.environ.get("GRAMPS_FS_AUTH_PROVIDER", "").strip()
            or str(
                _cfg_get("familysearch.auth-provider", AUTH_PROVIDER_FOUNDATION) or ""
            )
        )

        self.status_indicator = NullStatusIndicator()
        self._status_state: str = "DISCONNECTED"
        self._status_detail: str = "No token yet"
        self._status_http: int | None = None
        self._tools_window_shown: bool = False
        self._auth_win: Any = None

        env = (
            os.environ.get("GRAMPS_FS_ENV", "").strip().lower()
            or str(_cfg_get("familysearch.env", "") or "").strip().lower()
        )
        if env not in (ENV_BETA, ENV_PROD):
            legacy_server = _cfg_get("familysearch.server", None)
            if legacy_server is None:
                legacy_server = self._legacy_server
            env = ENV_BETA if int(legacy_server or 0) == 0 else ENV_PROD

        self._auth_method_chosen: str = (
            os.environ.get("GRAMPS_FS_AUTH_METHOD", "").strip().lower()
            or str(_cfg_get("familysearch.auth_method", AUTH_AUTO) or AUTH_AUTO)
            .strip()
            .lower()
        )
        if self._auth_method_chosen not in (
            AUTH_AUTO,
            AUTH_WEBKIT,
            AUTH_LOOPBACK,
            AUTH_MANUAL,
        ):
            self._auth_method_chosen = AUTH_AUTO

        self._beta_profile = self._build_profile(ENV_BETA)
        self._prod_profile = self._build_profile(ENV_PROD)
        self._profile: EnvProfile = (
            self._beta_profile if env == ENV_BETA else self._prod_profile
        )
        self._apply_profile(self._profile, clear_state=False)

        self.listen_host = "127.0.0.1"
        self.listen_port = 57938
        self.listen_path = "/familysearch-auth"
        self.listener: Listener | None = None
        self._auth_ui_cancelled: bool = False
        self._closing_auth_window: bool = False
        self._recompute_listener()

        global GLOBAL_SESSION, SESSION
        GLOBAL_SESSION = self
        SESSION = self
        try:
            Session._shared = self
            Session._last_instance = self
        except Exception:
            pass

        self._set_status("DISCONNECTED", "No token yet")
        _LIVE_SESSIONS.add(self)

        _dbg(
            f"Session initialised: env={self._profile.env} auth_provider={self.auth_provider}"
        )

    @classmethod
    def from_config(cls) -> "Session":
        """Build a session from config-backed values."""
        legacy_server = _cfg_get("familysearch.server", 0)
        legacy_app = _cfg_get("familysearch.app-key", "") or ""
        legacy_redirect = (
            _cfg_get("familysearch.redirect", "") or DEFAULT_LOOPBACK_REDIRECT
        )
        return cls(int(legacy_server or 0), str(legacy_app), str(legacy_redirect))

    def _build_profile(self, env: str) -> EnvProfile:
        """Build one beta/prod profile from env + config values."""
        env = (env or "").strip().lower()
        if env not in (ENV_BETA, ENV_PROD):
            env = ENV_PROD

        if env == ENV_BETA:
            fs_url = "https://beta.familysearch.org/"
            ident_url = "https://identbeta.familysearch.org/"
            api_url = "https://apibeta.familysearch.org/"
            web_url = "https://beta.familysearch.org/"

            app_key = (
                os.environ.get("GRAMPS_FS_BETA_APP_KEY", "").strip()
                or str(_cfg_get("familysearch.beta.app_key", "") or "").strip()
                or str(_cfg_get("familysearch.app-key", "") or "").strip()
                or (self._legacy_app_key if int(self._legacy_server or 0) == 0 else "")
            ).strip()

            redirect = (
                os.environ.get("GRAMPS_FS_BETA_REDIRECT", "").strip()
                or str(_cfg_get("familysearch.beta.redirect", "") or "").strip()
                or str(_cfg_get("familysearch.redirect", "") or "").strip()
                or (self._legacy_redirect or "")
                or DEFAULT_LOOPBACK_REDIRECT
            ).strip()

            return EnvProfile(
                env=ENV_BETA,
                fs_url=fs_url,
                ident_url=ident_url,
                api_url=api_url,
                web_url=web_url,
                app_key=app_key,
                redirect=redirect,
            )

        fs_url = "https://www.familysearch.org/"
        ident_url = "https://ident.familysearch.org/"
        api_url = "https://api.familysearch.org/"
        web_url = "https://www.familysearch.org/"

        app_key = (
            os.environ.get("GRAMPS_FS_PROD_APP_KEY", "").strip()
            or str(_cfg_get("familysearch.prod.app_key", "") or "").strip()
            or str(_cfg_get("familysearch.app-key", "") or "").strip()
            or (self._legacy_app_key if int(self._legacy_server or 0) != 0 else "")
        ).strip()

        redirect = (
            os.environ.get("GRAMPS_FS_PROD_REDIRECT", "").strip()
            or str(_cfg_get("familysearch.prod.redirect", "") or "").strip()
            or str(_cfg_get("familysearch.redirect", "") or "").strip()
            or (self._legacy_redirect or "")
            or DEFAULT_LOOPBACK_REDIRECT
        ).strip()

        return EnvProfile(
            env=ENV_PROD,
            fs_url=fs_url,
            ident_url=ident_url,
            api_url=api_url,
            web_url=web_url,
            app_key=app_key,
            redirect=redirect,
        )

    def _apply_profile(self, prof: EnvProfile, clear_state: bool = True) -> None:
        """Apply the chosen profile and optionally clear auth state."""
        if clear_state:
            self.authorization_epoch += 1
            lifecycle.invalidate()
            self.account_identity = None
        self._profile = prof
        self.fs_url = prof.fs_url
        self.ident_url = prof.ident_url
        self.api_url = prof.api_url
        self.web_url = prof.web_url
        self.app_key = (prof.app_key or "").strip()
        self.redirect = (prof.redirect or "").strip()

        if clear_state:
            try:
                self.cookies.clear()
            except Exception:
                pass
            self.access_token = None
            self.refresh_token = None
            self.id_token = None
            self.foundation_session_token = ""
            self.foundation_login_id = ""
            self._foundation_auth_payload = None
            self._auth_ui_cancelled = False
            self.connected = False
            self.last_probe_http = None
            self.last_probe_detail = ""
            self._oauth_code = ""
            self._oauth_error = ""
            self._oauth_state = ""
            self._pkce_verifier = ""
            self._pkce_challenge = ""
            self._set_status("DISCONNECTED", "Switched environment; no token")

        self._recompute_listener()

    @staticmethod
    def _response_is_empty_json(r: requests.Response) -> bool:
        try:
            if r.status_code == 204:
                return True
            clen = r.headers.get("Content-Length")
            if clen is not None and clen.strip() == "0":
                return True
            if not r.content:
                return True
            if hasattr(r, "text") and (r.text is None or r.text.strip() == ""):
                return True
        except Exception:
            pass
        return False

    def _iterate_ui_events(self) -> None:
        return

    def _get_parent_window(self) -> object | None:
        """Return no parent in a headless session."""
        return None

    def get_status_widget(self) -> object | None:
        """Use the active session's status indicator."""
        widget: object | None = self.status_indicator.create_widget()
        return widget

    def _set_status(
        self, state: str, detail: str = "", http: int | None = None
    ) -> None:
        """Keep status details local to the indicator."""
        self._status_state = state
        self._status_detail = detail or ""
        self._status_http = http
        _dbg(f"status: {state} http={http}")
        try:
            self.status_indicator.set(state, detail=detail, http=http)
        except Exception:
            pass

    def _supports_embedded_webkit(self) -> bool:
        return False

    def _open_auth_ui(
        self, auth_url: str, capture_code: bool = False, expected_state: str = ""
    ) -> bool:
        return False

    def _close_auth_window(self) -> None:
        self._closing_auth_window = True
        self._auth_win = None
        self._closing_auth_window = False

    def _prompt_for_auth_code(self, auth_url: str) -> str:
        try:
            if sys.stdin and sys.stdin.isatty():
                print(
                    "After approving access in your browser, paste the authorization code"
                    " or the full redirect URL here:"
                )
                text = input("> ").strip()
                params = _extract_redirect_params_from_text(text)
                if text.lower().startswith(
                    ("http://", "https://")
                ) and not self._validate_oauth_state(params):
                    return ""
                if "error" in params or "error_description" in params:
                    self._set_status("ERROR", "The provider declined authorisation")
                    return ""
                return (params.get("code", "") or "").strip()
        except Exception:
            pass
        return ""

    def _maybe_show_tools_window(self) -> None:
        return

    def _fs_join(self, base: str, path: str) -> str:
        return base.rstrip("/") + "/" + str(path).lstrip("/")

    def _using_foundation_middleware(self) -> bool:
        return self.auth_provider == AUTH_PROVIDER_FOUNDATION

    def _foundation_url(self, path: str) -> str:
        """Validate the configured endpoint even when credentials come from the environment."""
        return self._fs_join(endpoint_identity(self.foundation_base_url), path)

    def _foundation_proxy_url(self, path: str) -> str:
        return self._foundation_url("v1/fs/proxy/" + str(path).lstrip("/"))

    def _foundation_proxy_absolute_url(self, url: str) -> str:
        return self._foundation_url(
            "v1/fs/proxy-abs?" + urlencode({"url": str(url).strip()})
        )

    def _is_proxyable_foundation_url(self, url: str) -> bool:
        try:
            parsed = urlparse(str(url).strip())
        except Exception:
            return False
        host = (parsed.netloc or "").strip().lower()
        if not host:
            return False
        allowed = set()
        for candidate in (
            self.api_url,
            self.fs_url,
            self.web_url,
        ):
            try:
                candidate_host = (urlparse(candidate).netloc or "").strip().lower()
            except Exception:
                candidate_host = ""
            if candidate_host:
                allowed.add(candidate_host)
        if getattr(self._profile, "env", ENV_PROD) == ENV_PROD:
            allowed.add("familysearch.org")
        return host in allowed

    def _foundation_headers(
        self,
        *,
        include_session: bool = False,
        include_json: bool = False,
    ) -> dict[str, str]:
        headers = {"accept": "application/json"}
        if include_json:
            headers["content-type"] = "application/json"
        if self.foundation_access_code:
            headers["x-gramps-access-code"] = self.foundation_access_code
        if include_session and self.foundation_session_token:
            headers["authorization"] = "Bearer " + self.foundation_session_token
        return headers

    def _ensure_api_headers(
        self, kwargs: dict[str, Any], *, refreshed: bool = False
    ) -> None:
        """Apply credentials to a private copy, never to caller-owned headers."""
        headers = {
            key: value
            for key, value in (kwargs.get("headers") or {}).items()
            if not refreshed or key.lower() != "authorization"
        }
        kwargs["headers"] = headers
        present = {key.lower() for key in headers}
        if "accept" not in present:
            headers["accept"] = "application/x-fs-v1+json"
        if self._using_foundation_middleware() and self.foundation_access_code:
            if "x-gramps-access-code" not in present:
                headers["x-gramps-access-code"] = self.foundation_access_code
        auth_token = self.access_token
        if self._using_foundation_middleware() and self.foundation_session_token:
            auth_token = self.foundation_session_token
        if auth_token and "authorization" not in present:
            headers["authorization"] = "Bearer " + auth_token

    def _refresh_direct_access_token(self) -> bool:
        epoch = self.authorization_epoch
        if not self.authentication_current(epoch):
            return False
        refresh_token = (self.refresh_token or "").strip()
        if not refresh_token or not (self.app_key or "").strip():
            return False

        try:
            url = urljoin(self.ident_url, "cis-web/oauth2/v3/token")
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.app_key,
            }
            headers = {
                "accept": "application/json",
                "content-type": "application/x-www-form-urlencoded",
            }
            r = super().post(
                url,
                data=payload,
                headers=headers,
                verify=self.verify,
                timeout=_AUTH_TIMEOUT,
                allow_redirects=False,
            )
            data = _auth_response(r)
            if not self.authentication_current(epoch):
                return False
            access_token = data.get("access_token")
            if not access_token:
                _dbg(f"direct refresh failed HTTP {r.status_code}")
                return False
            self.access_token = access_token
            self.refresh_token = data.get("refresh_token") or refresh_token
            self.id_token = data.get("id_token") or self.id_token
            return True
        except Exception as e:
            _dbg(f"direct refresh exception: {type(e).__name__}")
            return False

    def _refresh_foundation_access_token(self) -> bool:
        epoch = self.authorization_epoch
        if not self.authentication_current(epoch):
            return False
        if (
            not self.foundation_base_url
            or not self.foundation_access_code
            or not self.foundation_session_token
            or not self.foundation_login_id
        ):
            return False

        try:
            r = super().post(
                self._foundation_url("v1/fs/token/refresh"),
                json={"login_id": self.foundation_login_id, "env": self._profile.env},
                headers=self._foundation_headers(
                    include_session=True, include_json=True
                ),
                verify=self.verify,
                timeout=_AUTH_TIMEOUT,
                allow_redirects=False,
            )
            data = _auth_response(r, self.foundation_login_id)
            if not self.authentication_current(epoch):
                return False
            session_token = data.get("foundation_session_token") or data.get(
                "access_token"
            )
            if not session_token:
                _dbg(f"foundation refresh failed HTTP {r.status_code}")
                return False
            self.access_token = session_token
            self.foundation_session_token = session_token
            return True
        except Exception as e:
            _dbg(f"foundation refresh exception: {type(e).__name__}")
            return False

    def refresh_access_token(self) -> bool:
        if self._using_foundation_middleware():
            return self._refresh_foundation_access_token()
        return self._refresh_direct_access_token()

    def send(
        self, request: requests.PreparedRequest, **kwargs: Any
    ) -> requests.Response:
        """Enforce write policy at dispatch and prevent credential-bearing redirects."""
        if website_mutation("POST", request.url or ""):
            lifecycle.check_connection(self)
        if website_mutation(request.method or "GET", request.url or ""):
            require_website_writes()
        if (
            "x-gramps-access-code" in request.headers
            or "authorization" in request.headers
        ):
            kwargs["allow_redirects"] = False
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _API_TIMEOUT
        return super().send(request, **kwargs)

    def _request_with_api_retry(
        self, method_name: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Retry once only after a successful refresh for the same account."""
        epoch = self.authorization_epoch
        previous_identity = self.account_identity
        method: Callable[..., requests.Response] = getattr(super(), method_name)
        _dbg(f"API request: {method_name.upper()}")
        response = method(url, **kwargs)
        if response.status_code != 401:
            return response
        if not self.authentication_current(epoch):
            return response
        if not self.refresh_access_token():
            if self.authentication_current(epoch):
                self._set_account_identity(None)
                self.connected = False
                self.last_probe_http = 401
                self.last_probe_detail = "Token refresh failed"
                self._set_status("API_FAIL", self.last_probe_detail, http=401)
            return response
        if not self.authentication_current(epoch):
            return response
        if self._account_probe_active:
            self._account_probe_refreshed = True
        if not self._account_probe_active and not self.probe_api(
            reason="token refresh"
        ):
            return response
        if not self.authentication_current(epoch):
            return response

        if not self._account_probe_active and previous_identity is None:
            # Two unidentified sign-ins are not evidence of the same account.
            self.authorization_epoch += 1
            lifecycle.invalidate()
            return response

        self._ensure_api_headers(kwargs, refreshed=True)
        _dbg(f"API retry after token refresh: {method_name.upper()}")
        return method(url, **kwargs)

    def _route_api_request(
        self, method_name: str, url: str | bytes, **kwargs: Any
    ) -> requests.Response:
        """Route relative API paths without attaching credentials to other origins."""
        text_url = url.decode("utf-8") if isinstance(url, bytes) else url
        if website_mutation("POST", text_url):
            lifecycle.check_connection(self)
        if website_mutation(method_name, text_url):
            require_website_writes()
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _API_TIMEOUT
        if text_url.lower().startswith(("http://", "https://")):
            if (
                not self._using_foundation_middleware()
                or not self._is_proxyable_foundation_url(text_url)
            ):
                _dbg(f"Absolute request: {method_name.upper()}")
                method: Callable[..., requests.Response] = getattr(super(), method_name)
                return method(text_url, **kwargs)
            target = self._foundation_proxy_absolute_url(text_url)
        elif self._using_foundation_middleware():
            target = self._foundation_proxy_url(text_url)
        else:
            target = self._fs_join(self.api_url, text_url)
        self._ensure_api_headers(kwargs)
        return self._request_with_api_retry(method_name, target, **kwargs)

    def get(self, url: str | bytes, **kwargs: Any) -> requests.Response:
        """Read a resource through the configured route."""
        return self._route_api_request("get", url, **kwargs)

    def post(
        self, url: str | bytes, data: object = None, json: object = None, **kwargs: Any
    ) -> requests.Response:
        """Submit form or JSON data with the native write policy."""
        return self._route_api_request("post", url, data=data, json=json, **kwargs)

    def head(self, url: str | bytes, **kwargs: Any) -> requests.Response:
        """Read resource metadata."""
        return self._route_api_request("head", url, **kwargs)

    def put(
        self, url: str | bytes, data: object = None, **kwargs: Any
    ) -> requests.Response:
        """Replace a resource with the native write policy."""
        return self._route_api_request("put", url, data=data, **kwargs)

    def patch(
        self, url: str | bytes, data: object = None, **kwargs: Any
    ) -> requests.Response:
        """Update a resource with the native write policy."""
        return self._route_api_request("patch", url, data=data, **kwargs)

    def delete(self, url: str | bytes, **kwargs: Any) -> requests.Response:
        """Delete a resource with the native write policy."""
        return self._route_api_request("delete", url, **kwargs)

    def write_log(self, text: str) -> None:
        _dbg(str(text))

    def get_url(
        self, url: str, headers: Mapping[str, str] | None = None, params: object = None
    ) -> requests.Response:
        """Read a resource for legacy callers."""
        return self.get(url, headers=headers or {}, params=params)

    def post_url(
        self, url: str, data: object = None, headers: Mapping[str, str] | None = None
    ) -> requests.Response:
        """Submit a resource for legacy callers."""
        return self.post(url, data=data, headers=headers or {})

    def head_url(
        self, url: str, headers: dict[str, str] | None = None
    ) -> requests.Response:
        """Bound metadata reads and leave forward resolution to the caller."""
        return self.head(
            url, headers=headers or {}, timeout=(5, 15), allow_redirects=False
        )

    @property
    def logged(self) -> bool:
        return bool(self.access_token)

    @logged.setter
    def logged(self, _val: bool) -> None:
        return

    @property
    def client_id(self) -> str:
        return self.app_key

    @client_id.setter
    def client_id(self, v: str) -> None:
        self.app_key = (v or "").strip()

    def get_jsonurl(self, url: str, headers: Mapping[str, str] | None = None) -> object:
        """GET json from an FS endpoint and smooth over the common edge cases."""
        try:
            r: object = self.get_url(url, headers=headers)
        except requests.exceptions.RequestException as e:
            self.write_log(f"API request failed: {type(e).__name__}")
            return None

        if r is None or r == "error":
            return r

        if not isinstance(r, requests.Response):
            return None

        if r.status_code == 403:
            try:
                msg = r.json().get("errors", [{}])[0].get("message")
            except Exception:
                msg = None
            if msg == "Unable to get ordinances.":
                return "error"

        if not 200 <= r.status_code < 300:
            self.write_log(f"API request failed: HTTP {r.status_code}")
            return None
        if self._response_is_empty_json(r):
            return {}

        try:
            return r.json()
        except Exception as e:
            self.write_log(f"API JSON decode failed: {type(e).__name__}")
            return None

    def _recompute_listener(self) -> None:
        """Recompute the loopback listener bind settings from the redirect url."""
        r = urlparse(self.redirect or DEFAULT_LOOPBACK_REDIRECT)
        self.listen_timeout = int(
            os.environ.get("GRAMPS_FS_LISTENER_TIMEOUT", str(self.listen_timeout))
            or str(self.listen_timeout)
        )
        if r.hostname in ("127.0.0.1", "localhost"):
            self.listen_host = r.hostname or "127.0.0.1"
            self.listen_port = r.port or 57938
            self.listen_path = r.path or "/familysearch-auth"
        else:
            self.listen_host = "127.0.0.1"
            self.listen_port = 57938
            self.listen_path = "/familysearch-auth"

    def listen(self) -> str:
        epoch = self.authorization_epoch
        while self.listener and self.listener.is_alive():
            if not self.authentication_current(epoch):
                return ""
            time.sleep(0.1)
            self._iterate_ui_events()

        if not self.authentication_current(epoch):
            return ""

        _dbg("listen(): finished")

        if self.listener and self.listener.error:
            self._set_status("ERROR", "OAuth callback listener failed")
            return ""

        if self.listener and (
            "error_description" in self.listener.result
            or "error" in self.listener.result
        ):
            self._set_status("ERROR", "The provider declined authorisation")
            return ""

        if self.listener and not self._validate_oauth_state(self.listener.result):
            return ""

        return self.listener.result.get("code", "") if self.listener else ""

    def _validate_oauth_state(self, params: dict[str, str] | None) -> bool:
        expected_state = (self._oauth_state or "").strip()
        if not expected_state:
            return True

        got_state = ((params or {}).get("state", "") or "").strip()
        if got_state == expected_state:
            return True

        if got_state:
            self._set_status("ERROR", "OAuth state mismatch")
        else:
            self._set_status("ERROR", "OAuth state missing from callback")

        _dbg("oauth state validation failed")
        return False

    def canonical_web_url(self, url: str) -> str:
        """Normalize FamilySearch web URLs for the current environment."""
        if not url:
            return ""
        url = str(url).strip()
        if not url.startswith(("http://", "https://")):
            return url
        if getattr(self._profile, "env", ENV_PROD) == ENV_BETA:
            return url
        try:
            p = urlparse(url)
            host = (p.netloc or "").lower()
            if host in (
                "beta.familysearch.org",
                "familysearch.org",
                "www.familysearch.org",
            ):
                return urlunparse(
                    (
                        p.scheme or "https",
                        "www.familysearch.org",
                        p.path or "",
                        p.params or "",
                        p.query or "",
                        p.fragment or "",
                    )
                )
            return url
        except Exception:
            return url

    def _set_account_identity(self, identity: AccountIdentity | None) -> None:
        """Invalidate reviews on identity changes without treating a rename as one."""
        previous = self.account_identity
        before = (previous.issuer, previous.identifier) if previous else None
        after = (identity.issuer, identity.identifier) if identity else None
        if before != after:
            self.authorization_epoch += 1
            lifecycle.invalidate()
        self.account_identity = identity

    def probe_api(self, reason: str = "") -> bool:
        """Check API access and capture only authenticated current-user metadata."""
        epoch = self.authorization_epoch
        if not self.authentication_current(epoch):
            return False
        if not self.access_token:
            self._set_account_identity(None)
            self.connected = False
            self.last_probe_http = None
            self.last_probe_detail = "No access token"
            self._set_status(
                "DISCONNECTED", f"{reason}: no token" if reason else "No token"
            )
            return False

        self._set_status(
            "PROBING",
            (
                f"{reason}: GET platform/users/current"
                if reason
                else "GET platform/users/current"
            ),
        )
        previous_probe = self._account_probe_active
        previous_refresh = self._account_probe_refreshed
        self._account_probe_active = True
        self._account_probe_refreshed = False
        try:
            r = self.get("platform/users/current", timeout=(5, 15))
            if not self.authentication_current(epoch):
                return False
            http = r.status_code
            identity = None
            if http == 200:
                try:
                    identity = AccountIdentity.from_current_user(r.json(), self.api_url)
                except (ValueError, TypeError):
                    pass
            if not self.authentication_current(epoch):
                return False
            if (
                self._account_probe_refreshed
                and identity is None
                and self.account_identity is None
            ):
                self.authorization_epoch += 1
                lifecycle.invalidate()
            self._set_account_identity(identity)
            self.last_probe_http = http
            self.last_probe_detail = (
                "API probe OK" if http == 200 else "API probe failed"
            )
            if http == 200:
                self.connected = True
                self._set_status("CONNECTED", "API probe OK", http=http)
                self._maybe_show_tools_window()
                return True
            self.connected = False
            self._set_status(
                "API_FAIL",
                "API probe failed",
                http=http,
            )
            return False
        except Exception as e:
            if not self.authentication_current(epoch):
                return False
            self._set_account_identity(None)
            self.connected = False
            self.last_probe_http = None
            self.last_probe_detail = f"API probe failed: {type(e).__name__}"
            self._set_status("ERROR", self.last_probe_detail)
            return False
        finally:
            self._account_probe_active = previous_probe
            self._account_probe_refreshed = previous_refresh

    def get_current_person(self) -> str:
        if not self.access_token:
            raise FSException("Not connected (no access token).")
        r = self.get("platform/tree/current-person")
        return r.text

    def logout(self) -> None:
        """Forget local credentials first, then make a bounded revocation request."""
        request = self.begin_logout()
        if request is not None:
            request.revoke()

    def begin_logout(self) -> LogoutRequest | None:
        """Clear local authentication synchronously and detach any remote request."""
        self.authorization_epoch += 1
        lifecycle.invalidate()
        self.account_identity = None
        request = None
        if (
            self._using_foundation_middleware()
            and self.foundation_base_url
            and self.foundation_access_code
            and self.foundation_session_token
            and self.foundation_login_id
        ):
            try:
                request = LogoutRequest(
                    self._foundation_url("v1/fs/logout"),
                    payload={
                        "login_id": self.foundation_login_id,
                        "env": self._profile.env,
                    },
                    headers=self._foundation_headers(
                        include_session=True, include_json=True
                    ),
                    verify=self.verify,
                )
            except ValidationError:
                _dbg("Middleware revocation skipped: invalid endpoint")
        self.access_token = None
        self.refresh_token = None
        self.id_token = None
        self.foundation_session_token = ""
        self.foundation_login_id = ""
        self._foundation_auth_payload = None
        self._auth_ui_cancelled = True
        self._oauth_state = ""
        self._oauth_code = ""
        self._oauth_error = ""
        self.username = ""
        self._pkce_verifier = ""
        self._pkce_challenge = ""
        try:
            self.cookies.clear()
        except Exception:
            pass
        self.connected = False
        self.last_probe_http = None
        self.last_probe_detail = "Logged out"
        self._set_status("DISCONNECTED", "Logged out")
        return request

    def authentication_current(self, epoch: int | None = None) -> bool:
        """Reject retained objects and replies belonging to a previous login."""
        if self.configuration_identity != configuration_identity():
            self.begin_logout()
            release_session(self)
        return not self._credentials_invalidated and (
            epoch is None or epoch == self.authorization_epoch
        )

    def release_credentials(self) -> None:
        """Make an obsolete object unusable even when an add-on retains its alias."""
        self._set_account_identity(None)
        self._credentials_invalidated = True
        self.foundation_access_code = ""
        self._auth_ui_cancelled = True
        self._close_auth_window()

    def _available_methods(self) -> list[str]:
        methods = [AUTH_AUTO, AUTH_LOOPBACK, AUTH_MANUAL]
        if (not win()) and self._supports_embedded_webkit():
            methods.insert(1, AUTH_WEBKIT)
        return methods

    def _choose_effective_method(self, requested: str) -> str:
        requested = (requested or AUTH_AUTO).strip().lower()
        avail = self._available_methods()
        if requested != AUTH_AUTO and requested in avail:
            return requested

        if (not win()) and self._supports_embedded_webkit():
            return AUTH_WEBKIT

        if _is_loopback_redirect(self.redirect or ""):
            return AUTH_LOOPBACK
        return AUTH_MANUAL

    def login(self, username: str = "", password: str = "") -> bool:
        self.username = username or self.username or ""
        return True

    def _open_browser_url(self, url: str) -> bool:
        try:
            return bool(webbrowser.open(url, new=1, autoraise=True))
        except Exception as e:
            _dbg(f"browser open failed: {type(e).__name__}")
            return False

    def _print_browser_url(self, url: str) -> None:
        """Offer the manual fallback only on an interactive terminal."""
        try:
            if sys.stdout and sys.stdout.isatty():
                print(
                    _("Open this URL in your browser to continue FamilySearch login:")
                )
                print(url)
        except Exception:
            pass

    def _choose_foundation_method(self, requested: str) -> str:
        requested = (requested or AUTH_AUTO).strip().lower()
        if requested == AUTH_MANUAL:
            return AUTH_MANUAL
        if requested == AUTH_WEBKIT:
            if (not win()) and self._supports_embedded_webkit():
                return AUTH_WEBKIT
            return AUTH_LOOPBACK
        if requested == AUTH_LOOPBACK:
            return AUTH_LOOPBACK
        if (not win()) and self._supports_embedded_webkit():
            return AUTH_WEBKIT
        return AUTH_LOOPBACK

    def _launch_foundation_login_ui(self, browser_url: str, method: str) -> None:
        method = (method or AUTH_AUTO).strip().lower()
        if method == AUTH_WEBKIT and (not win()):
            self._set_status("AWAITING_BROWSER", "Opening embedded login window")
            if self._open_auth_ui(browser_url, capture_code=False):
                return
            self._set_status(
                "AWAITING_BROWSER",
                "Embedded WebKit unavailable; opening system browser",
            )

        if method == AUTH_MANUAL:
            self._set_status(
                "AWAITING_BROWSER", "Open the middleware login URL in your browser"
            )
            self._print_browser_url(browser_url)
            return

        self._set_status("AWAITING_BROWSER", "Opening middleware login in browser")
        opened = self._open_browser_url(browser_url)
        if not opened:
            self._set_status(
                "AWAITING_BROWSER", "Open the middleware login URL in your browser"
            )
            self._print_browser_url(browser_url)

    def _poll_foundation_login(
        self, login_id: str, poll_interval: float, timeout_s: int
    ) -> dict[str, Any]:
        epoch = self.authorization_epoch
        deadline = time.monotonic() + max(1, int(timeout_s or self.listen_timeout))
        if not login_id or login_id in (".", ".."):
            return {}
        url = self._foundation_url("v1/fs/login/status/" + quote(login_id, safe=""))
        headers = self._foundation_headers()

        while time.monotonic() < deadline:
            if not self.authentication_current(epoch):
                return {}
            if self._auth_ui_cancelled:
                self._set_status("DISCONNECTED", "Login canceled")
                return {}
            self._set_status("AWAITING_BROWSER", "Waiting for middleware approval")
            try:
                r = super().get(
                    url,
                    headers=headers,
                    verify=self.verify,
                    timeout=_AUTH_TIMEOUT,
                    allow_redirects=False,
                )
            except Exception as e:
                self._set_status(
                    "ERROR", f"Middleware status failed: {type(e).__name__}"
                )
                _dbg(f"foundation status exception: {type(e).__name__}")
                return {}

            try:
                data = _auth_response(r, login_id)
            except Exception as e:
                self._set_status("ERROR", "Middleware returned non-JSON status")
                _dbg(f"foundation status non-JSON: {type(e).__name__}")
                return {}

            if not self.authentication_current(epoch):
                return {}

            if self._auth_ui_cancelled:
                self._set_status("DISCONNECTED", _("Login cancelled"))
                return {}
            if not 200 <= r.status_code < 300:
                self._set_status(
                    "ERROR",
                    "Middleware status request failed",
                    http=r.status_code,
                )
                return {}

            if not data:
                self._set_status("ERROR", "Middleware returned invalid status payload")
                return {}

            status = str(data.get("status") or "").strip().lower()
            if status == "approved":
                token = data.get("foundation_session_token") or data.get("access_token")
                if not token:
                    self._set_status(
                        "ERROR", "Middleware approval payload is incomplete"
                    )
                    return {}
                return {"login_id": login_id, "foundation_session_token": token}
            if status == "failed":
                self._set_status(
                    "ERROR",
                    "Middleware login failed",
                )
                return {}

            self._set_status("AWAITING_BROWSER", "Waiting for FamilySearch approval")
            remaining = max(0.0, deadline - time.monotonic())
            time.sleep(min(remaining, max(3.0, poll_interval)))
            self._iterate_ui_events()

        self._set_status("ERROR", "Timed out waiting for middleware approval")
        return {}

    def _authorize_via_foundation(self, method: str) -> str:
        epoch = self.authorization_epoch
        if not self.authentication_current(epoch):
            return ""
        if not self.foundation_base_url:
            self._set_status(
                "ERROR", "Foundation middleware base URL is not configured"
            )
            return ""
        if not self.foundation_access_code:
            self._set_status(
                "ERROR", "Foundation middleware access code is not configured"
            )
            return ""

        self._foundation_auth_payload = None
        self.foundation_session_token = ""
        self.foundation_login_id = ""
        self._auth_ui_cancelled = False
        self._set_status("AUTHORIZING", "Starting middleware login")
        try:
            r = super().post(
                self._foundation_url("v1/fs/login/start"),
                json={"env": self._profile.env, "username": self.username or ""},
                headers=self._foundation_headers(include_json=True),
                verify=self.verify,
                timeout=_AUTH_TIMEOUT,
                allow_redirects=False,
            )
            data = _auth_response(r)
        except Exception as e:
            _dbg(f"foundation start exception: {type(e).__name__}")
            self._set_status(
                "ERROR", f"Middleware login start failed: {type(e).__name__}"
            )
            return ""

        if not self.authentication_current(epoch):
            return ""
        if not data:
            self._set_status(
                "ERROR", "Middleware login start failed", http=r.status_code
            )
            return ""

        login_id = data.get("login_id")
        browser_url = data.get("browser_url")
        try:
            poll_interval = float(data.get("poll_interval") or 2.0)
            parsed = urlparse(browser_url if isinstance(browser_url, str) else "")
            endpoint_identity(f"{parsed.scheme}://{parsed.netloc}")
        except (TypeError, ValueError, OverflowError, ValidationError):
            self._set_status("ERROR", _("Invalid middleware login response"))
            return ""
        if (
            not isinstance(login_id, str)
            or login_id in ("", ".", "..")
            or not isinstance(browser_url, str)
            or not math.isfinite(poll_interval)
        ):
            self._set_status(
                "ERROR", "Middleware login start returned an incomplete payload"
            )
            return ""

        effective = self._choose_foundation_method(method)
        self._launch_foundation_login_ui(browser_url, effective)
        try:
            approved = self._poll_foundation_login(
                login_id, poll_interval=poll_interval, timeout_s=self.listen_timeout
            )
        finally:
            if effective == AUTH_WEBKIT:
                self._close_auth_window()
        if not approved or not self.authentication_current(epoch):
            return ""

        self._foundation_auth_payload = approved
        return login_id

    def _apply_foundation_login_payload(self, data: dict[str, Any]) -> bool:
        if not self.authentication_current():
            return False
        foundation_session_token = data.get("foundation_session_token")
        login_id = data.get("login_id")
        if (
            not isinstance(foundation_session_token, str)
            or not foundation_session_token
            or not isinstance(login_id, str)
            or not login_id
        ):
            self._set_status("ERROR", "Middleware approval payload is incomplete")
            return False

        self.access_token = foundation_session_token
        self.refresh_token = None
        self.id_token = None
        self.foundation_session_token = foundation_session_token
        self.foundation_login_id = login_id
        self._foundation_auth_payload = None
        self._oauth_state = ""
        self._set_status("TOKEN_ACQUIRED", "Proxy session acquired from middleware")
        try:
            self.probe_api(reason="post-token")
        except Exception as e:
            _dbg(f"foundation probe_api failed: {type(e).__name__}")
        return True

    def _get_token_via_foundation(self, login_id: str) -> bool:
        if not self.authentication_current():
            return False
        login_id = (login_id or "").strip()
        data = self._foundation_auth_payload
        if data is None:
            if not login_id:
                self._set_status("ERROR", "No middleware login session")
                return False
            data = self._poll_foundation_login(login_id, poll_interval=1.0, timeout_s=5)
            if not data:
                return False
        if not login_id or data.get("login_id") != login_id:
            self._foundation_auth_payload = None
            self._set_status("ERROR", _("Middleware approval is for a different login"))
            return False
        return self._apply_foundation_login_payload(data)

    def authorize(self, username: str | None = None, *args: Any, **kwargs: Any) -> str:
        """Pick the active env/method and start oauth"""
        if not self.authentication_current():
            return ""
        if username:
            self.username = username

        # env
        forced_env = os.environ.get("GRAMPS_FS_ENV", "").strip().lower()
        env = forced_env or str(_cfg_get("familysearch.env", "") or "").strip().lower()
        if env not in (ENV_BETA, ENV_PROD):
            legacy_server = _cfg_get("familysearch.server", self._legacy_server)
            env = ENV_BETA if int(legacy_server or 0) == 0 else ENV_PROD

        prof = self._beta_profile if env == ENV_BETA else self._prod_profile
        self._apply_profile(prof, clear_state=True)

        forced_method = os.environ.get("GRAMPS_FS_AUTH_METHOD", "").strip().lower()
        req_method = forced_method or self._auth_method_chosen or AUTH_AUTO

        if self._using_foundation_middleware():
            return self._authorize_via_foundation(req_method) or ""

        if not (self.app_key or "").strip():
            self._set_status(
                "ERROR",
                "No app key (client_id) configured (Integrations ? FamilySearch ? App key)",
            )
            return ""
        if not (self.redirect or "").strip():
            self._set_status(
                "ERROR",
                "No redirect configured (Integrations ? FamilySearch ? Redirect URL)",
            )
            return ""

        effective = self._choose_effective_method(req_method)
        return self._oauth_authorize_only(effective) or ""

    def get_token(self, auth_code: str) -> bool:
        """Exchange auth code for an access token."""
        epoch = self.authorization_epoch
        if not self.authentication_current(epoch):
            return False
        if self._using_foundation_middleware():
            return self._get_token_via_foundation(auth_code)
        if not auth_code:
            self._set_status("ERROR", "No auth code")
            return False
        try:
            self._set_status("EXCHANGING_TOKEN", "Posting code to token endpoint")
            url = urljoin(self.ident_url, "cis-web/oauth2/v3/token")
            payload = {
                "grant_type": "authorization_code",
                "redirect_uri": self.redirect,
                "client_id": self.app_key,
                "code": auth_code,
            }
            if self._pkce_verifier:
                payload["code_verifier"] = self._pkce_verifier
            headers = {
                "accept": "application/json",
                "content-type": "application/x-www-form-urlencoded",
            }
            _dbg("Exchanging authorisation code")
            r = super().post(
                url,
                data=payload,
                headers=headers,
                verify=self.verify,
                timeout=_AUTH_TIMEOUT,
                allow_redirects=False,
            )

            try:
                data = _auth_response(r)
            except Exception as e:
                self._set_status(
                    "ERROR", "Token endpoint returned non-JSON", http=r.status_code
                )
                _dbg(f"get_token(): non-JSON: {type(e).__name__}")
                return False

            if not self.authentication_current(epoch):
                return False
            if data.get("access_token"):
                self.access_token = data["access_token"]
                self.refresh_token = data.get("refresh_token")
                self.id_token = data.get("id_token")
                self._oauth_state = ""
                self._set_status("TOKEN_ACQUIRED", "Access token acquired")
                try:
                    self.probe_api(reason="post-token")
                except Exception as e:
                    _dbg(f"get_token(): probe_api failed: {type(e).__name__}")
                return True

            self._set_status("ERROR", "Token exchange failed", http=r.status_code)
            _dbg(f"get_token(): failed HTTP {r.status_code}")
            return False
        except Exception as e:
            _dbg(f"get_token(): exception: {type(e).__name__}")
            self._set_status("ERROR", f"token exchange failed: {type(e).__name__}")
            return False

    def _auth_url(self, state: str) -> str:
        base = urljoin(self.ident_url, "cis-web/oauth2/v3/authorization")
        params = {
            "client_id": self.app_key,
            "redirect_uri": self.redirect,
            "response_type": "code",
            "scope": self.oauth_scope,
            "state": state,
        }
        if self._pkce_challenge:
            params["code_challenge"] = self._pkce_challenge
            params["code_challenge_method"] = "S256"
        if self.username:
            params["username"] = self.username
        return base + "?" + urlencode(params)

    def _oauth_authorize_only(self, method: str) -> str:
        """Run just the authorize half of oauth and return the code"""
        method = (method or AUTH_AUTO).strip().lower()

        if method == AUTH_LOOPBACK and not _is_loopback_redirect(self.redirect):
            self._set_status(
                "ERROR", "Loopback method requires a localhost redirect URL"
            )
            return ""

        state = secrets.token_urlsafe(18)
        self._oauth_state = state
        self._pkce_verifier = _generate_pkce_verifier()
        self._pkce_challenge = _generate_pkce_challenge(self._pkce_verifier)
        auth_url = self._auth_url(state)
        self._oauth_code = ""
        self._oauth_error = ""

        # loopback wins when the redirect is loopback-capable.
        if _is_loopback_redirect(self.redirect):
            return self._authorize_via_loopback(auth_url)
        if method == AUTH_WEBKIT and (not win()):
            return self._authorize_via_webkit_capture(auth_url, expected_state=state)
        return self._authorize_via_manual(auth_url)

    def _authorize_via_loopback(self, auth_url: str) -> str:
        """redirect flow to capture the oauth code"""
        self._set_status("AUTHORIZING", "Preparing loopback listener")
        self._recompute_listener()
        self.listener = Listener(
            self.listen_host, self.listen_port, self.listen_path, self.listen_timeout
        )
        self.listener.start()

        self._set_status("AUTHORIZING", "Opening system browser (loopback callback)")
        if not self._open_browser_url(auth_url):
            self._print_browser_url(auth_url)

        code = self.listen().strip()
        if code:
            self._set_status("AUTH_CODE_RECEIVED", "Auth code received")
        return code

    def _authorize_via_webkit_capture(self, auth_url: str, expected_state: str) -> str:
        """Use embedded webkit to capture the auth code directly."""
        epoch = self.authorization_epoch
        if win():
            self._set_status("ERROR", "WebKit method is not available on Windows")
            return ""
        if not self._supports_embedded_webkit():
            self._set_status(
                "ERROR", "Embedded WebKit not available; use manual method"
            )
            return ""

        ok = self._open_auth_ui(
            auth_url, capture_code=True, expected_state=expected_state
        )
        if not ok:
            self._set_status(
                "ERROR", "Embedded WebKit not available; use manual method"
            )
            return ""

        self._set_status("AUTHORIZING", "Waiting for redirect (capturing code)")
        deadline = time.time() + self.listen_timeout
        while time.time() < deadline and not self._oauth_code and not self._oauth_error:
            if not self.authentication_current(epoch) or self._auth_ui_cancelled:
                return ""
            time.sleep(0.1)
            self._iterate_ui_events()

        if not self.authentication_current(epoch):
            return ""
        if self._oauth_error:
            self._set_status("ERROR", "The provider declined authorisation")
            self._close_auth_window()
            return ""

        if not self._oauth_code:
            self._set_status("ERROR", "Timed out waiting for redirect")
            self._close_auth_window()
            return ""

        self._set_status("AUTH_CODE_RECEIVED", "Auth code received")
        self._close_auth_window()
        return self._oauth_code

    def _authorize_via_manual(self, auth_url: str) -> str:
        """Open the browser and ask the user to paste the code back. (usually for Windows)"""
        epoch = self.authorization_epoch
        self._set_status("AUTHORIZING", "Opening system browser (manual code entry)")
        if not self._open_browser_url(auth_url):
            self._print_browser_url(auth_url)

        code = self._prompt_for_auth_code(auth_url)
        if not self.authentication_current(epoch):
            return ""
        if not code:
            self._set_status("ERROR", "No code provided")
            return ""

        self._set_status("AUTH_CODE_RECEIVED", "Auth code received")
        return code


def release_session(session: Session) -> None:
    """Detach every shared alias of an obsolete session without touching a new login."""
    global GLOBAL_SESSION, SESSION
    session.release_credentials()
    if GLOBAL_SESSION is session:
        GLOBAL_SESSION = None
    if SESSION is session:
        SESSION = None
    if Session._shared is session:
        Session._shared = None
    if Session._last_instance is session:
        Session._last_instance = None
    _LIVE_SESSIONS.discard(session)


def cb_authentication_settings_changed(*args: Any) -> None:
    """Invalidate live reviews immediately when their authentication context changes."""
    identity = configuration_identity()
    for session in list(_LIVE_SESSIONS):
        if session.configuration_identity != identity:
            session.begin_logout()
            release_session(session)


def get_active_session() -> Session | None:
    """Return the current session without creating a new connection."""
    return (
        GLOBAL_SESSION
        or SESSION
        or getattr(Session, "_shared", None)
        or getattr(Session, "_last_instance", None)
    )


# A module-owned listener avoids retaining each session and does not remove
# callbacks while ConfigManager is iterating its notification list.
_AUTHENTICATION_SETTING_CALLBACKS = [
    config.connect(key, cb_authentication_settings_changed)
    for key in (
        "familysearch.enable",
        "familysearch.server",
        "familysearch.app-key",
        "familysearch.redirect",
        "familysearch.auth-provider",
        "familysearch.middleware.base-url",
        "familysearch.middleware.access-code",
        "familysearch.middleware.credential-id",
        "familysearch.middleware.credential-endpoint",
        "familysearch.env",
        "familysearch.scope",
        "familysearch.beta.app_key",
        "familysearch.beta.redirect",
        "familysearch.prod.app_key",
        "familysearch.prod.redirect",
    )
]
