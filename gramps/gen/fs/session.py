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

# ------------------------
# Python modules
# ------------------------
import base64
import hashlib
import logging
import math
import os
import re
import secrets
import socket
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from io import BytesIO
from typing import Any, Callable, ClassVar, Concatenate, ParamSpec, TypeVar
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

# ------------------------
# Third-party modules
# ------------------------
import certifi
import requests

# ------------------------
# Gramps modules
# ------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.constfunc import win

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
_DEBUG_LOGGING_CONFIGURED = False

GLOBAL_SESSION: "Session | None" = None
SESSION: "Session | None" = None

DEFAULT_LOOPBACK_REDIRECT = "http://127.0.0.1:57938/familysearch-auth"
_API_READ_RETRIES = 2
_API_RETRY_WAIT_S = 30.0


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


def _dbg(msg: str) -> None:
    if not _debug_enabled():
        return
    _configure_debug_logging()
    LOG.debug(msg)


def _safe(s: str | None, max_len: int = 900) -> str:
    if s is None:
        return ""
    s = str(s)
    return s if len(s) <= max_len else (s[:max_len] + "...(truncated)...")


def _mask(s: str | None, keep: int = 6) -> str:
    if not s:
        return ""
    s = str(s)
    if len(s) <= keep:
        return "*" * len(s)
    return s[:keep] + ("*" * (len(s) - keep))


_LOG_REDACTED = "redacted"
_SENSITIVE_LOG_KEYS = {
    "access_token",
    "api_key",
    "app_key",
    "client_id",
    "client_secret",
    "code",
    "code_challenge",
    "code_verifier",
    "email",
    "error",
    "error_description",
    "id_token",
    "ip_address",
    "refresh_token",
    "redirect_uri",
    "state",
    "token",
    "username",
}

_SENSITIVE_URL_RE = re.compile(
    r"(?i)([?&])(client_id|redirect_uri|state|code|code_challenge|code_verifier|access_token|refresh_token|id_token|ip_address)=([^&#]*)"
)
_SENSITIVE_ENCODED_URL_RE = re.compile(
    r"(?i)(%3[fF]|%26)(client_id|redirect_uri|state|code|code_challenge|code_verifier|access_token|refresh_token|id_token|ip_address)%3[dD]([^%#&]*)"
)


def _is_sensitive_log_key(key: str | None) -> bool:
    key = (key or "").strip().lower()
    if not key:
        return False
    if key in _SENSITIVE_LOG_KEYS:
        return True
    return "token" in key or "secret" in key


def _safe_log_value(key: str | None, value: Any, max_len: int = 220) -> str:
    if value is None:
        return ""
    text = str(value)
    if _is_sensitive_log_key(key):
        return _LOG_REDACTED
    return _safe(text, max_len)


def _safe_mapping_for_log(values: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in (values or {}).items():
        if isinstance(value, (list, tuple)):
            safe[key] = [_safe_log_value(key, item) for item in value]
        else:
            safe[key] = _safe_log_value(key, value)
    return safe


def _safe_url_for_log(url: str | None, max_len: int = 500) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        query = "redacted" if parsed.query else ""
        fragment = _LOG_REDACTED if parsed.fragment else ""
        sanitized = urlunparse(
            (
                parsed.scheme,
                parsed.hostname or "",
                parsed.path,
                parsed.params,
                query,
                fragment,
            )
        )
        sanitized = _SENSITIVE_URL_RE.sub(r"\1\2=redacted", sanitized)
        sanitized = _SENSITIVE_ENCODED_URL_RE.sub(r"\1\2%3Dredacted", sanitized)
        return _safe(sanitized, max_len)
    except Exception:
        return "(invalid URL)"


def _safe_http_request_line_for_log(first_line: str | None, max_len: int = 350) -> str:
    first_line = (first_line or "").strip()
    if not first_line:
        return ""
    parts = first_line.split(" ")
    if len(parts) < 2:
        return _safe(first_line, max_len)
    method = parts[0]
    target = _safe_url_for_log(parts[1], max_len=max_len)
    rest = " ".join(parts[2:]).strip()
    safe_line = " ".join(part for part in (method, target, rest) if part)
    return _safe(safe_line, max_len)


def _cookie_summary(jar) -> str:
    try:
        items: list[str] = []
        for c in jar:
            items.append(f"{c.name}@{c.domain}")
        items = sorted(set(items))
        if not items:
            return "(none)"
        if len(items) > 25:
            return ", ".join(items[:25]) + f", ...(+{len(items) - 25})"
        return ", ".join(items)
    except Exception:
        return "(unavailable)"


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
    if text.startswith("http://") or text.startswith("https://"):
        try:
            qs = parse_qs(urlparse(text).query, keep_blank_values=True)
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

    def __init__(self, *args, **kwargs):
        self._dbstate = None
        self._uistate = None
        self._track = None
        self._last_person_handle = None

    def bind_context(self, dbstate=None, uistate=None, track=None, person_handle=None):
        if dbstate is not None:
            self._dbstate = dbstate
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

    def __init__(self):
        self.state = "DISCONNECTED"
        self.detail = ""
        self.http = None

    def create_widget(self):
        return None

    def show_window(self, parent=None):
        return None

    def set(self, state: str, detail: str = "", http: int | None = None):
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

    def run(self):
        try:
            _dbg(
                f"Listener starting; bind {self.host}:{self.port} "
                f"expected_path={self.expected_path!r} timeout={self.timeout_s}s"
            )
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((self.host, self.port))
                s.listen(5)
                s.settimeout(self.timeout_s)

                try:
                    conn, addr = s.accept()
                except socket.timeout:
                    raise TimeoutError(
                        f"Callback not received within {self.timeout_s}s"
                    )

                _dbg(f"Listener accepted connection from {addr}")
                with conn:
                    raw = conn.recv(8192)
                    text = raw.decode("utf-8", errors="replace")
                    first_line = text.splitlines()[0] if text else ""
                    _dbg(
                        "Listener first line: "
                        f"{_safe_http_request_line_for_log(first_line, 350)}"
                    )

                    parts = first_line.split(" ")
                    req_path = parts[1] if len(parts) >= 2 else ""
                    path_only = req_path.split("?", 1)[0] if req_path else ""
                    query = req_path.split("?", 1)[1] if "?" in req_path else ""

                    if (
                        self.expected_path
                        and path_only
                        and path_only != self.expected_path
                    ):
                        _dbg(
                            f"Listener WARNING: unexpected path {path_only!r} "
                            f"expected {self.expected_path!r}"
                        )

                    qs = parse_qs(query, keep_blank_values=True)
                    self.result = {k: (v[0] if v else "") for k, v in qs.items()}
                    _dbg("Listener received callback parameters")

                    if "error" in self.result or "error_description" in self.result:
                        msg = (
                            "Access denied or error returned. You can close this tab.\n"
                        )
                    else:
                        msg = "Success! You can now return to Gramps.\n"

                    conn.sendall(b"HTTP/1.1 200 OK\r\n")
                    conn.sendall(f"Content-Length: {len(msg)}\r\n".encode("utf-8"))
                    conn.sendall(b"Content-Type: text/plain\r\n\r\n")
                    conn.sendall(msg.encode("utf-8"))
        except Exception as e:
            self.error = f"Callback failed: {type(e).__name__}"
            _dbg(f"Listener exception: {self.error}")


AUTH_AUTO = "auto"
AUTH_WEBKIT = "webkit"
AUTH_LOOPBACK = "loopback"
AUTH_MANUAL = "manual"

AUTH_PROVIDER_DIRECT = "direct"
AUTH_PROVIDER_FOUNDATION = "foundation"

ENV_BETA = "beta"
ENV_PROD = "prod"


@dataclass(frozen=True)
class EnvProfile:

    env: str
    fs_url: str
    ident_url: str
    api_url: str
    web_url: str
    app_key: str
    redirect: str


# ------------------------------------------------------------
# _AuthContext
# ------------------------------------------------------------
@dataclass(frozen=True)
class _AuthContext:
    """Identify the sign-in and endpoints associated with an HTTP request."""

    generation: int
    provider: str
    environment: str
    api_url: str
    ident_url: str
    middleware_url: str
    login_id: str


def _normalize_auth_provider(value: str) -> str:
    value = (value or AUTH_PROVIDER_DIRECT).strip().lower()
    if value == AUTH_PROVIDER_FOUNDATION:
        return AUTH_PROVIDER_FOUNDATION
    return AUTH_PROVIDER_DIRECT


def _normalize_base_url(value: str) -> str:
    return (value or "").strip().rstrip("/")


_ProfileParams = ParamSpec("_ProfileParams")
_ProfileResult = TypeVar("_ProfileResult")


class Session(requests.Session):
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

    def __init__(self, server: int = 0, app_key: str = "", redirect: str = ""):
        super().__init__()

        self.verify = certifi.where()
        try:
            self.max_redirects = 10
        except Exception:
            pass

        self._legacy_server = int(server or 0)
        self._legacy_app_key = (app_key or "").strip()
        self._legacy_redirect = (redirect or "").strip()

        self.auth_generation = 0
        self._auth_state_lock = threading.RLock()
        self._api_retry_context: _AuthContext | None = None
        self._api_retry_until = 0.0
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.id_token: str | None = None
        # Serializes token refreshes so concurrent 401s (e.g. from the
        # importer's worker threads) don't each kick off their own
        # refresh request against the same login.
        self._token_refresh_lock = threading.Lock()
        self.foundation_base_url: str = _normalize_base_url(
            os.environ.get("GRAMPS_FS_FOUNDATION_BASE_URL", "").strip()
            or str(_cfg_get("familysearch.middleware.base-url", "") or "").strip()
        )
        self.foundation_access_code: str = (
            os.environ.get("GRAMPS_FS_FOUNDATION_ACCESS_CODE", "").strip()
            or str(_cfg_get("familysearch.middleware.access-code", "") or "").strip()
        )
        self.foundation_session_token: str = ""
        self.foundation_login_id: str = ""
        self._foundation_auth_payload: dict[str, Any] | None = None
        self.last_recovery_kind: str = "none"
        self.connected: bool = False
        self.last_probe_http: int | None = None
        self.last_probe_detail: str = ""
        self.username: str = ""
        self._oauth_code: str = ""
        self._oauth_error: str = ""
        self._auth_failure_kind: str = ""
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
        self.api_timeout_s: int = int(
            os.environ.get("GRAMPS_FS_API_TIMEOUT", "30") or "30"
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

        _dbg(
            "Session initialized: "
            f"env={self._profile.env} auth_provider={self.auth_provider}"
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

    @staticmethod
    def _with_auth_state_lock(
        method: Callable[Concatenate[Session, _ProfileParams], _ProfileResult],
    ) -> Callable[Concatenate[Session, _ProfileParams], _ProfileResult]:
        """Serialize a profile update with requests from the same session.

        :param method: The profile method to protect.
        :returns: The method with its authorization lock held during the call.
        """

        @wraps(method)
        def locked(
            self: Session, *args: _ProfileParams.args, **kwargs: _ProfileParams.kwargs
        ) -> _ProfileResult:
            """Call the profile method while holding the session lock."""
            with self._auth_state_lock:  # pylint: disable=protected-access
                return method(self, *args, **kwargs)

        return locked

    @_with_auth_state_lock
    def _apply_profile(self, prof: EnvProfile, clear_state: bool = True) -> None:
        """Apply the chosen profile and optionally clear authorization.


        :param prof: The selected beta or production endpoints.
        :param clear_state: Whether this starts a new authorization generation.
        """
        self._profile = prof
        self.fs_url = prof.fs_url
        self.ident_url = prof.ident_url
        self.api_url = prof.api_url
        self.web_url = prof.web_url
        self.app_key = (prof.app_key or "").strip()
        self.redirect = (prof.redirect or "").strip()

        if clear_state:
            self.auth_generation = getattr(self, "auth_generation", 0) + 1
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
            self.last_recovery_kind = "none"
            self.last_probe_http = None
            self.last_probe_detail = ""
            self._oauth_code = ""
            self._oauth_error = ""
            self._auth_failure_kind = ""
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

    def _get_parent_window(self):
        return None

    def get_status_widget(self):
        return self.status_indicator.create_widget()

    def get_authentication_error(self) -> str:
        """
        Explain a failed sign-in without exposing credentials or response bodies.

        :returns: A translated explanation and suggested recovery action.
        """
        detail = (self._status_detail or "").lower()
        oauth_error = (self._oauth_error or detail.partition(" ")[0]).lower()
        kind = self._auth_failure_kind
        if not kind:
            if self._auth_ui_cancelled or detail in (
                "login canceled",
                "login cancelled",
                "no code provided",
            ):
                kind = "cancelled"
            elif oauth_error == "access_denied":
                kind = "consent"
            elif "ssl" in detail or "certificate" in detail:
                kind = "certificate"
            elif "timeout" in detail or "timed out" in detail:
                kind = "timeout"
            elif "connectionerror" in detail:
                kind = "connection"
            elif any(
                text in detail
                for text in ("not configured", "no app key", "no redirect configured")
            ):
                kind = "configuration"
        messages = {
            "browser-challenge": _(
                "A browser challenge is blocking the middleware. Contact the "
                "middleware administrator to allow Gramps API requests."
            ),
            "unexpected-response": _(
                "The middleware returned an unexpected response. "
                "Check its address in Preferences."
            ),
            "cancelled": _(
                "FamilySearch sign-in was canceled. Sign in again when ready."
            ),
            "consent": _(
                "FamilySearch access was declined. Sign in again and allow "
                "Gramps to access your account."
            ),
            "certificate": _(
                "The secure connection could not be verified. Check your system "
                "clock and the certificate files supplied with Gramps."
            ),
            "timeout": _(
                "FamilySearch sign-in timed out. Check your connection and "
                "complete the browser sign-in before trying again."
            ),
            "connection": _(
                "The sign-in service could not be reached. Check your network "
                "connection and middleware address in Preferences."
            ),
            "configuration": _(
                "FamilySearch sign-in is not configured. Check the integration "
                "settings in Preferences."
            ),
        }
        if kind == "unexpected-response" and self._status_http is not None:
            return (
                _(
                    "The middleware returned an unexpected response (HTTP %s). "
                    "Check its address in Preferences."
                )
                % self._status_http
            )
        if kind in messages:
            return messages[kind]
        if self._status_http is not None:
            http_messages = {
                401: _(
                    "The sign-in service rejected the credentials (HTTP 401). "
                    "Check your middleware access code and selected server "
                    "in Preferences."
                ),
                403: _(
                    "The sign-in service refused the request (HTTP 403). "
                    "Check your access approval or contact the "
                    "middleware administrator."
                ),
            }
            return http_messages.get(
                self._status_http,
                _(
                    "The sign-in service returned HTTP %s. Try again later; "
                    "if the problem continues, contact the middleware administrator."
                )
                % self._status_http,
            )
        return _(
            "FamilySearch sign-in failed. Check the integration settings "
            "in Preferences and try again."
        )

    def _authentication_response(
        self, response: requests.Response
    ) -> dict[str, Any] | None:
        """
        Validate a middleware response without copying its body into errors.

        :param response: The response to a sign-in request.
        :returns: The JSON object, or ``None`` for a failed response.
        """
        self._auth_failure_kind = ""
        if response.headers.get("cf-mitigated", "").lower() == "challenge":
            self._auth_failure_kind = "browser-challenge"
        else:
            try:
                data = response.json()
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self._auth_failure_kind = "unexpected-response"
            elif response.status_code < 400:
                return data
        details = {
            "browser-challenge": _("The middleware requires a browser challenge."),
            "unexpected-response": _("Middleware returned an unexpected response."),
        }
        self._set_status(
            "ERROR",
            details.get(
                self._auth_failure_kind, _("Middleware sign-in request failed.")
            ),
            http=response.status_code,
        )
        return None

    def _set_authentication_exception(self, error: Exception, stage: str) -> None:
        """
        Classify transport failures without displaying exception text.

        :param error: The exception raised by the sign-in request.
        :param stage: The translated description of the failed operation.
        """
        if isinstance(error, requests.exceptions.SSLError):
            self._auth_failure_kind = "certificate"
        elif isinstance(error, requests.exceptions.Timeout):
            self._auth_failure_kind = "timeout"
        elif isinstance(error, requests.exceptions.ConnectionError):
            self._auth_failure_kind = "connection"
        elif isinstance(
            error,
            (
                requests.exceptions.InvalidURL,
                requests.exceptions.InvalidSchema,
                requests.exceptions.MissingSchema,
            ),
        ):
            self._auth_failure_kind = "configuration"
        elif isinstance(error, OSError) and any(
            text in str(error).lower() for text in ("certificate", "cacert.pem")
        ):
            self._auth_failure_kind = "certificate"
        else:
            self._auth_failure_kind = ""
        self._set_status("ERROR", stage)
        _dbg(f"{stage} {type(error).__name__}")

    def _set_status(self, state: str, detail: str = "", http: int | None = None):
        self._status_state = state
        self._status_detail = detail or ""
        self._status_http = http
        _dbg(f"status: {state} detail={_safe(detail, 220)} http={http}")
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
                if (
                    text.startswith("http://") or text.startswith("https://")
                ) and not self._validate_oauth_state(params):
                    return ""
                if "error" in params or "error_description" in params:
                    self._set_status("ERROR", "FamilySearch authorization was declined")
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
        return self._fs_join(self.foundation_base_url, path)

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

    def _clone_kwargs(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        cloned = dict(kwargs)
        headers = cloned.get("headers")
        if isinstance(headers, dict):
            cloned["headers"] = dict(headers)
        return cloned

    def _ensure_api_headers(self, kwargs):
        headers = kwargs.setdefault("headers", {})
        if not any(k.lower() == "accept" for k in headers.keys()):
            headers["accept"] = "application/x-fs-v1+json"
        if self._using_foundation_middleware() and self.foundation_access_code:
            if not any(k.lower() == "x-gramps-access-code" for k in headers.keys()):
                headers["x-gramps-access-code"] = self.foundation_access_code
        auth_token = self.access_token
        if self._using_foundation_middleware() and self.foundation_session_token:
            auth_token = self.foundation_session_token
        if auth_token and not any(k.lower() == "authorization" for k in headers.keys()):
            headers["authorization"] = "Bearer " + auth_token

    def _mark_auth_required(self, http: int) -> None:
        """Discard expired credentials without starting a login flow.

        :param http: The response status that invalidated authorization.
        """
        self.auth_generation += 1
        self.last_recovery_kind = "auth_required"
        self.connected = False
        self.access_token = None
        self.refresh_token = None
        self.foundation_session_token = ""
        self._foundation_auth_payload = None
        self._set_status("AUTH_REQUIRED", _("Sign in to FamilySearch again."), http)

    def _observe_api_response(self, response: Any) -> bool:
        """Expose safe recovery state without trusting arbitrary upstream text.

        :param response: The actual API or middleware HTTP response.
        :returns: Whether middleware explicitly requires a new user sign-in.
        """
        status = response.status_code
        if status >= 400 and self._using_foundation_middleware():
            try:
                payload = response.json()
            except (ValueError, TypeError):
                payload = None
            if (
                isinstance(payload, dict)
                and isinstance(payload.get("error"), str)
                and payload.get("error")
                in {"familysearch_session_unavailable", "refresh_failed"}
                and payload.get("reauth_required") is True
            ):
                self._mark_auth_required(status)
                return True
        if status in (429, 502, 503, 504):
            context = self._auth_context()
            if self._api_retry_context != context:
                self._api_retry_context = context
                self._api_retry_until = 0.0
            self._api_retry_until = max(
                self._api_retry_until,
                time.monotonic() + self._api_retry_delay(response, 1.0),
            )
            self.last_recovery_kind = "temporary_failure"
            self._set_status(
                "API_FAIL",
                _("FamilySearch is temporarily unavailable. Try again later."),
                status,
            )
        elif status == 403:
            self.last_recovery_kind = "access_denied"
            self._set_status(
                "API_FAIL", _("FamilySearch access was not permitted."), status
            )
        elif 200 <= status < 300 and time.monotonic() >= self._api_retry_until:
            recovering = self.last_recovery_kind != "none"
            self.last_recovery_kind = "none"
            if recovering and self.access_token:
                self.connected = True
                self._set_status("CONNECTED", _("Connection restored."), status)
        return False

    def _auth_context(self) -> _AuthContext:
        """Read the sign-in identity while holding ``_auth_state_lock``.

        :returns: The generation and endpoints belonging to this sign-in.
        """
        return _AuthContext(
            self.auth_generation,
            self.auth_provider,
            self._profile.env,
            self.api_url,
            self.ident_url,
            self.foundation_base_url,
            self.foundation_login_id,
        )

    @staticmethod
    def _unavailable_response(status: int = 503) -> requests.Response:
        """Represent failed recovery without exposing transport details.

        :param status: The HTTP-equivalent failure status.
        :returns: An empty failure response for the original caller.
        """
        response = requests.Response()
        response.status_code = status
        response.raw = BytesIO()
        return response

    def _refresh_access_token(
        self, context: _AuthContext, rejected_token: str | None
    ) -> tuple[bool, requests.Response | None]:
        """Serialize refreshes and discard results from an earlier sign-in.

        :param context: The identity that sent the rejected request.
        :param rejected_token: The credential used by that request.
        :returns: Whether a usable token exists, and any recovery failure.
        """
        with self._token_refresh_lock:
            with self._auth_state_lock:
                if context != self._auth_context():
                    return False, None
                if rejected_token != self.access_token:
                    return bool(self.access_token), None
                foundation = self._using_foundation_middleware()
                options: dict[str, Any]
                if foundation:
                    if not (
                        self.foundation_base_url
                        and self.foundation_access_code
                        and self.foundation_session_token
                        and self.foundation_login_id
                    ):
                        self._mark_auth_required(401)
                        return False, None
                    url = self._foundation_url("v1/fs/token/refresh")
                    options = {
                        "json": {
                            "login_id": context.login_id,
                            "env": context.environment,
                        },
                        "headers": self._foundation_headers(
                            include_session=True, include_json=True
                        ),
                    }
                else:
                    if not self.refresh_token or not self.app_key:
                        self._mark_auth_required(401)
                        return False, None
                    url = urljoin(self.ident_url, "cis-web/oauth2/v3/token")
                    options = {
                        "data": {
                            "grant_type": "refresh_token",
                            "refresh_token": self.refresh_token,
                            "client_id": self.app_key,
                        },
                        "headers": {
                            "accept": "application/json",
                            "content-type": "application/x-www-form-urlencoded",
                        },
                    }
            try:
                response = super().post(
                    url, verify=self.verify, timeout=self.api_timeout_s, **options
                )
                try:
                    data = response.json()
                except (ValueError, TypeError):
                    data = None
            except requests.RequestException as error:
                _dbg(f"token refresh exception: {type(error).__name__}")
                response, data = self._unavailable_response(), None

            with self._auth_state_lock:
                if context != self._auth_context():
                    return False, None
                if rejected_token != self.access_token:
                    return bool(self.access_token), None
                if response.status_code >= 400:
                    expired = response.status_code == 401 or (
                        not foundation
                        and response.status_code == 400
                        and isinstance(data, dict)
                        and isinstance(data.get("error"), str)
                        and data.get("error")
                        in {"invalid_grant", "invalid_token", "login_required"}
                    )
                    if not self._observe_api_response(response) and expired:
                        self._mark_auth_required(response.status_code)
                    return False, response
                token = ""
                if isinstance(data, dict):
                    value = (
                        (
                            data.get("foundation_session_token")
                            or data.get("access_token")
                        )
                        if foundation
                        else data.get("access_token")
                    )
                    if isinstance(value, str):
                        token = value.strip()
                if not token:
                    response = self._unavailable_response(502)
                    self._observe_api_response(response)
                    return False, response
                self.access_token = token
                if foundation:
                    self.foundation_session_token = token
                elif isinstance(data, dict) and isinstance(
                    data.get("refresh_token"), str
                ):
                    self.refresh_token = (
                        data["refresh_token"].strip() or self.refresh_token
                    )
                return True, None

    def refresh_access_token(self) -> bool:
        """Refresh the current sign-in without restoring discarded credentials.

        :returns: Whether a current access token is available after recovery.
        """
        with self._auth_state_lock:
            context, token = self._auth_context(), self.access_token
        refreshed, _ = self._refresh_access_token(context, token)
        return refreshed

    def _request_with_api_retry(
        self,
        method_name: str,
        url: str,
        *,
        _query_only: bool = False,
        _context: _AuthContext | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """Retry a safe read once and retain the actual recovery failure.

        :param method_name: The requests transport method.
        :param url: The already routed destination.
        :param _query_only: Whether this POST is the read-only match query.
        :param _context: The identity used when routing the request.
        :param kwargs: Transport options, including the original headers.
        :returns: The API response or the failed recovery response.
        :raises FSException: If the sign-in changes while work is in flight.
        """
        with self._auth_state_lock:
            context = _context or self._auth_context()
            if context != self._auth_context():
                raise FSException(_("The FamilySearch session changed. Try again."))
            authorization = next(
                (
                    value
                    for key, value in kwargs.get("headers", {}).items()
                    if key.lower() == "authorization"
                ),
                "",
            )
            token = (
                authorization.removeprefix("Bearer ")
                if authorization.startswith("Bearer ")
                else self.access_token
            )
        _dbg(f"{method_name.upper()} {_safe_url_for_log(url)}")
        response = self._request_with_cooldown(method_name, url, context, **kwargs)
        with self._auth_state_lock:
            if context != self._auth_context():
                raise FSException(_("The FamilySearch session changed. Try again."))
            rotated = token != self.access_token and response.status_code == 401
            if not rotated and self._observe_api_response(response):
                return response
            if response.status_code != 401:
                return response
        if method_name.lower() not in {"get", "head"} and not (
            method_name.lower() == "post" and _query_only
        ):
            return response
        refreshed, failure = self._refresh_access_token(context, token)
        with self._auth_state_lock:
            if (
                not refreshed
                and self.access_token is None
                and self.last_recovery_kind == "auth_required"
            ):
                return failure if failure is not None else response
            if context != self._auth_context():
                raise FSException(_("The FamilySearch session changed. Try again."))
            if not refreshed:
                return failure if failure is not None else response
            retry_kwargs = self._clone_kwargs(kwargs)
            headers = retry_kwargs.setdefault("headers", {})
            for key in list(headers):
                if key.lower() == "authorization":
                    del headers[key]
            headers["authorization"] = "Bearer " + str(self.access_token)
        _dbg(
            f"{method_name.upper()} {_safe_url_for_log(url)} retry after token refresh"
        )
        response = self._request_with_cooldown(
            method_name, url, context, **retry_kwargs
        )
        with self._auth_state_lock:
            if context != self._auth_context():
                raise FSException(_("The FamilySearch session changed. Try again."))
            if not self._observe_api_response(response) and response.status_code == 401:
                self._mark_auth_required(401)
        return response

    @staticmethod
    def _api_retry_delay(response: requests.Response, fallback: float) -> float:
        """Read the server's delay without shortening a valid Retry-After.

        :param response: The temporary failure response.
        :param fallback: The delay for absent or malformed server guidance.
        :returns: A finite, nonnegative delay in seconds.
        """
        value = response.headers.get("Retry-After")
        if value is not None:
            try:
                delay = float(value)
            except (ValueError, TypeError):
                try:
                    date = parsedate_to_datetime(value)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    delay = max(0.0, date.timestamp() - time.time())
                except (ValueError, TypeError, OverflowError):
                    delay = -1.0
            if math.isfinite(delay) and delay >= 0:
                return delay
        try:
            payload = response.json()
            value = payload.get("retry_after") if isinstance(payload, dict) else None
            if not isinstance(value, bool) and isinstance(value, (int, float, str)):
                delay = float(value)
                if math.isfinite(delay) and delay >= 0:
                    return delay
        except (ValueError, TypeError, OverflowError):
            pass
        return fallback

    def _request_with_cooldown(
        self, method_name: str, url: str, context: _AuthContext, **kwargs: Any
    ) -> requests.Response:
        """Share server cooldowns and bound retries to safe GET and HEAD reads.

        :param method_name: The transport method; writes are never replayed.
        :param url: The routed API endpoint.
        :param context: The sign-in identity belonging to this request.
        :param kwargs: Options forwarded unchanged to requests.
        :returns: The final response, or a local 429 while a long cooldown lasts.
        :raises FSException: If the sign-in changes while waiting or sending.
        :raises requests.RequestException: If a transport failure persists.
        """
        method = getattr(super(), method_name)
        safe_read = method_name.lower() in {"get", "head"}
        deadline = time.monotonic() + _API_RETRY_WAIT_S
        response: requests.Response | None = None
        for attempt in range(_API_READ_RETRIES + 1):
            while True:
                with self._auth_state_lock:
                    if context != self._auth_context():
                        raise FSException(
                            _("The FamilySearch session changed. Try again.")
                        )
                    if self._api_retry_context != context:
                        self._api_retry_context = context
                        self._api_retry_until = 0.0
                    now = time.monotonic()
                    remaining = self._api_retry_until - now
                    if remaining <= 0:
                        break
                    if now >= deadline:
                        if response is not None:
                            return response
                        blocked = self._unavailable_response(429)
                        blocked.headers["Retry-After"] = str(math.ceil(remaining))
                        blocked.headers["Content-Type"] = "application/json"
                        blocked.raw = BytesIO(b'{"error":"rate_limited"}')
                        return blocked
                if threading.current_thread() is threading.main_thread():
                    self._iterate_ui_events()
                time.sleep(min(remaining, deadline - now, 0.1))
            if response is not None:
                response.close()
            try:
                response = method(url, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as error:
                with self._auth_state_lock:
                    if context != self._auth_context():
                        raise FSException(
                            _("The FamilySearch session changed. Try again.")
                        ) from error
                    if (
                        not safe_read
                        or isinstance(error, requests.exceptions.SSLError)
                        or attempt == _API_READ_RETRIES
                        or time.monotonic() >= deadline
                    ):
                        raise
                    response = self._unavailable_response()
            with self._auth_state_lock:
                if context != self._auth_context():
                    raise FSException(_("The FamilySearch session changed. Try again."))
                if response.status_code not in {429, 502, 503, 504}:
                    return response
                delay = self._api_retry_delay(response, float(2**attempt))
                self._api_retry_until = max(
                    self._api_retry_until, time.monotonic() + delay
                )
                self.last_recovery_kind = "temporary_failure"
                self._set_status(
                    "API_FAIL",
                    _("FamilySearch is temporarily unavailable. Try again later."),
                    response.status_code,
                )
                if (
                    not safe_read
                    or attempt == _API_READ_RETRIES
                    or self._api_retry_until > deadline
                ):
                    return response
        assert response is not None
        return response

    def _route_api_request(
        self, method_name: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Route an API request using one snapshot of the active sign-in.

        :param method_name: The requests method to invoke.
        :param url: A relative API path or an absolute resource URL.
        :param kwargs: Transport options forwarded to requests.
        :returns: The routed response.
        """
        with self._auth_state_lock:
            kwargs = self._clone_kwargs(kwargs)
            kwargs.setdefault("timeout", self.api_timeout_s)
            text_url = str(url)
            query_only = (
                method_name.lower() == "post"
                and urlparse(text_url).path.strip("/") == "platform/tree/matches"
            )
            routed = False
            if self._using_foundation_middleware() and text_url.startswith(
                ("http://", "https://")
            ):
                if self._is_proxyable_foundation_url(text_url):
                    url = self._foundation_proxy_absolute_url(text_url)
                    routed = True
            elif text_url.startswith(("http://", "https://")):
                target = urlparse(text_url)
                api = urlparse(self.api_url)
                routed = (target.scheme, target.netloc) == (api.scheme, api.netloc)
            elif not text_url.startswith("http"):
                url = (
                    self._foundation_proxy_url(text_url)
                    if self._using_foundation_middleware()
                    else self._fs_join(self.api_url, text_url)
                )
                routed = True
            if routed:
                self._ensure_api_headers(kwargs)
            context = self._auth_context()
        if routed:
            return self._request_with_api_retry(
                method_name, url, _query_only=query_only, _context=context, **kwargs
            )
        _dbg(f"{method_name.upper()} {_safe_url_for_log(url)}")
        return getattr(super(), method_name)(url, **kwargs)

    def get(self, url, **kwargs):
        return self._route_api_request("get", url, **kwargs)

    def post(self, url, **kwargs):
        return self._route_api_request("post", url, **kwargs)

    def head(self, url, **kwargs):
        return self._route_api_request("head", url, **kwargs)

    def put(self, url, **kwargs):
        return self._route_api_request("put", url, **kwargs)

    def patch(self, url, **kwargs):
        return self._route_api_request("patch", url, **kwargs)

    def delete(self, url, **kwargs):
        return self._route_api_request("delete", url, **kwargs)

    def write_log(self, text: str) -> None:
        _dbg(str(text))

    def get_url(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> requests.Response:
        """
        Request an API endpoint with optional transport settings.

        :param url: The endpoint or absolute URL.
        :param headers: Additional request headers.
        :param params: URL query parameters.
        :param kwargs: Additional request options, including redirect handling.
        :returns: The HTTP response.
        """
        return self.get(url, headers=headers or {}, params=params, **kwargs)

    def post_url(self, url, data=None, headers=None):
        return self.post(url, data=data, headers=headers or {})

    def head_url(self, url, headers=None):
        return self.head(url, headers=headers or {})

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

    def get_jsonurl(self, url: str, headers: dict | None = None):
        """GET json from an FS endpoint and smooth over the common edge cases."""
        try:
            r = self.get_url(url, headers=headers)
        except requests.exceptions.RequestException as e:
            self.write_log(f"WARNING: API request failed: {type(e).__name__}")
            return None

        if r is None or r == "error":
            return r

        if isinstance(r, requests.Response) and self._response_is_empty_json(r):
            return {}

        if not isinstance(r, requests.Response):
            return None

        if r.status_code == 401:
            self.write_log("WARNING: API request failed: HTTP 401")
            return None

        if r.status_code == 403:
            try:
                msg = r.json().get("errors", [{}])[0].get("message")
            except Exception:
                msg = None
            if msg == "Unable to get ordinances.":
                return "error"

        if r.status_code >= 400:
            self.write_log(f"WARNING: API request failed: HTTP {r.status_code}")
            return None

        try:
            return r.json()
        except Exception as e:
            self.write_log(f"WARNING: API JSON decode failed: {type(e).__name__}")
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
        """Wait for the OAuth callback and return its authorization code.

        :returns: The authorization code, or an empty string on failure.
        """
        while self.listener and self.listener.is_alive():
            time.sleep(0.1)
            self._iterate_ui_events()

        _dbg("listen(): callback completed")

        if self.listener and self.listener.error:
            self._set_status("ERROR", "OAuth callback failed")
            return ""

        if self.listener and (
            "error_description" in self.listener.result
            or "error" in self.listener.result
        ):
            self._oauth_error = (
                "access_denied"
                if self.listener.result.get("error") == "access_denied"
                else ""
            )
            self._auth_failure_kind = "consent" if self._oauth_error else ""
            self._set_status("ERROR", _("FamilySearch authorization failed."))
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

    def probe_api(self, reason: str = "") -> bool:
        """Check authorization without changing a superseding sign-in.

        :param reason: The diagnostic context for this connection check.
        :returns: Whether the current sign-in passed the API check.
        """
        with self._auth_state_lock:
            context = self._auth_context()
            if not self.access_token:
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
        try:
            response = self.get("platform/users/current")
        except Exception as error:
            with self._auth_state_lock:
                if context == self._auth_context():
                    self.connected = False
                    self.last_probe_http = None
                    self.last_probe_detail = f"API probe failed: {type(error).__name__}"
                    self._set_status("ERROR", self.last_probe_detail)
            return False
        with self._auth_state_lock:
            if context != self._auth_context():
                return False
            http = response.status_code
            self.last_probe_http = http
            self.last_probe_detail = "OK" if http == 200 else f"HTTP {http}"
            self.connected = http == 200
            if self.connected:
                self._set_status("CONNECTED", "API probe OK", http=http)
                self._maybe_show_tools_window()
                return True
            self._set_status("API_FAIL", "API probe failed", http=http)
            return False

    def get_current_person(self) -> str:
        if not self.access_token:
            raise FSException("Not connected (no access token).")
        r = self.get("platform/tree/current-person")
        return r.text

    def logout(self) -> None:
        """Discard local authorization before notifying the middleware."""
        with self._auth_state_lock:
            notify = bool(
                self._using_foundation_middleware()
                and self.foundation_base_url
                and self.foundation_access_code
                and self.foundation_session_token
                and self.foundation_login_id
            )
            url = self._foundation_url("v1/fs/logout")
            payload = {"login_id": self.foundation_login_id, "env": self._profile.env}
            headers = self._foundation_headers(include_session=True, include_json=True)
            self.auth_generation += 1
            self.access_token = None
            self.refresh_token = None
            self.id_token = None
            self.foundation_session_token = ""
            self.foundation_login_id = ""
            self._foundation_auth_payload = None
            self._auth_ui_cancelled = True
            self._oauth_state = ""
            self._pkce_verifier = ""
            self._pkce_challenge = ""
            self.cookies.clear()
            self.connected = False
            self.last_recovery_kind = "none"
            self.last_probe_http = None
            self.last_probe_detail = "Logged out"
            self._set_status("DISCONNECTED", "Logged out")
        if notify:
            try:
                super().post(
                    url,
                    json=payload,
                    headers=headers,
                    verify=self.verify,
                    timeout=self.api_timeout_s,
                )
            except requests.RequestException as error:
                _dbg(f"foundation logout exception: {type(error).__name__}")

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
        """Show a login link only in an interactive terminal, never captured logs."""
        try:
            if sys.stdout and sys.stdout.isatty():
                print("Open this URL in your browser to continue FamilySearch login:")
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
        if _debug_enabled():
            self._print_browser_url(browser_url)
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
        self._auth_failure_kind = ""
        self._oauth_error = ""
        deadline = time.time() + max(1, int(timeout_s or self.listen_timeout))
        url = self._foundation_url(f"v1/fs/login/status/{login_id}")
        headers = self._foundation_headers()

        while time.time() < deadline:
            if self._auth_ui_cancelled:
                self._set_status("DISCONNECTED", "Login canceled")
                return {}
            self._set_status("AWAITING_BROWSER", "Waiting for middleware approval")
            try:
                response = super().get(
                    url, headers=headers, verify=self.verify, timeout=self.api_timeout_s
                )
            except Exception as error:
                self._set_authentication_exception(
                    error, _("Could not check middleware sign-in status.")
                )
                return {}

            data = self._authentication_response(response)
            if data is None:
                return {}

            status = str(data.get("status") or "").strip().lower()
            if status == "approved":
                return data
            if status == "failed":
                self._oauth_error = (
                    "access_denied" if data.get("error") == "access_denied" else ""
                )
                self._set_status(
                    "ERROR",
                    _("Middleware sign-in failed."),
                )
                return {}

            self._set_status("AWAITING_BROWSER", "Waiting for FamilySearch approval")
            time.sleep(max(3.0, float(poll_interval or 2.0)))
            self._iterate_ui_events()

        self._set_status("ERROR", "Timed out waiting for middleware approval")
        return {}

    def _authorize_via_foundation(self, method: str) -> str:
        self._auth_failure_kind = ""
        self._oauth_error = ""
        self._auth_ui_cancelled = False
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
        self._set_status("AUTHORIZING", "Starting middleware login")
        try:
            response = super().post(
                self._foundation_url("v1/fs/login/start"),
                json={"env": self._profile.env, "username": self.username or ""},
                headers=self._foundation_headers(include_json=True),
                verify=self.verify,
                timeout=self.api_timeout_s,
            )
        except Exception as error:
            self._set_authentication_exception(
                error, _("Middleware sign-in could not start.")
            )
            return ""

        data = self._authentication_response(response)
        if data is None:
            return ""

        login_id = str(data.get("login_id") or "").strip()
        browser_url = str(data.get("browser_url") or "").strip()
        try:
            poll_interval = float(data.get("poll_interval") or 2.0)
        except (TypeError, ValueError):
            poll_interval = -1.0
        if not login_id or not browser_url or not 0 < poll_interval < float("inf"):
            self._auth_failure_kind = "unexpected-response"
            self._set_status(
                "ERROR",
                _("Middleware returned an unexpected response."),
                http=response.status_code,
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
        if not approved:
            return ""

        self._foundation_auth_payload = approved
        return login_id

    def _apply_foundation_login_payload(self, data: dict[str, Any]) -> bool:
        """Install completed middleware authorization atomically.

        :param data: The approved middleware login response.
        :returns: Whether the response contains a usable session credential.
        """
        foundation_session_token = (
            str(data.get("foundation_session_token") or "").strip()
            or str(data.get("access_token") or "").strip()
        )
        login_id = str(data.get("login_id") or "").strip() or self.foundation_login_id
        if not foundation_session_token or not login_id:
            self._set_status("ERROR", "Middleware approval payload is incomplete")
            return False

        with self._auth_state_lock:
            self.auth_generation = getattr(self, "auth_generation", 0) + 1
            self.last_recovery_kind = "none"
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
        login_id = (login_id or "").strip()
        data = self._foundation_auth_payload
        if data is None:
            if not login_id:
                self._set_status("ERROR", "No middleware login session")
                return False
            data = self._poll_foundation_login(login_id, poll_interval=1.0, timeout_s=5)
            if not data:
                return False
        if login_id and not str(data.get("login_id") or "").strip():
            data = dict(data)
            data["login_id"] = login_id
        return self._apply_foundation_login_payload(data)

    def authorize(self, username: str | None = None, *args, **kwargs) -> str:
        """Pick the active env/method and start oauth"""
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
            _dbg(f"POST {url}")
            r = super().post(
                url,
                data=payload,
                headers=headers,
                verify=self.verify,
                timeout=self.api_timeout_s,
            )

            try:
                data = r.json()
            except Exception as e:
                self._set_status(
                    "ERROR", "Token endpoint returned non-JSON", http=r.status_code
                )
                _dbg(f"get_token(): non-JSON: {type(e).__name__}")
                return False

            if isinstance(data, dict) and data.get("access_token"):
                with self._auth_state_lock:
                    self.auth_generation = getattr(self, "auth_generation", 0) + 1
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
        self._print_browser_url(auth_url)
        opened = False
        try:
            opened = bool(webbrowser.open(auth_url, new=1, autoraise=True))
        except Exception as e:
            _dbg(f"loopback browser open failed: {type(e).__name__}")

        if not opened:
            self._print_browser_url(auth_url)

        code = self.listen().strip()
        if code:
            self._set_status("AUTH_CODE_RECEIVED", "Auth code received")
        return code

    def _authorize_via_webkit_capture(self, auth_url: str, expected_state: str) -> str:
        """Use embedded webkit to capture the auth code directly."""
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
            time.sleep(0.1)
            self._iterate_ui_events()

        if self._oauth_error:
            self._set_status("ERROR", self._oauth_error)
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
        self._set_status("AUTHORIZING", "Opening system browser (manual code entry)")
        self._print_browser_url(auth_url)
        opened = False
        try:
            opened = bool(webbrowser.open(auth_url, new=1, autoraise=True))
        except Exception as e:
            _dbg(f"manual browser open failed: {type(e).__name__}")

        if not opened:
            self._print_browser_url(auth_url)

        code = self._prompt_for_auth_code(auth_url)
        if not code:
            self._set_status("ERROR", "No code provided")
            return ""

        self._set_status("AUTH_CODE_RECEIVED", "Auth code received")
        return code


def get_active_session():
    return (
        GLOBAL_SESSION
        or SESSION
        or getattr(Session, "_shared", None)
        or getattr(Session, "_last_instance", None)
    )
