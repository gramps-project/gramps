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
FamilySearch session/auth helper (GTK wrapper).
"""

from __future__ import annotations

import math
import os
import sys
import threading
from importlib import import_module
from collections.abc import Callable
from typing import Any, NamedTuple
from urllib.parse import urlparse

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib  # noqa: E402

from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.constfunc import win
from gramps.gen.fs import session as fs_session_core

sys.modules.setdefault("gramps.gui.fs.session", sys.modules[__name__])
_ = glocale.translation.gettext

FSException = fs_session_core.FSException
FSPermission = fs_session_core.FSPermission
FamilySearchSession = fs_session_core.FamilySearchSession
Listener = fs_session_core.Listener
EnvProfile = fs_session_core.EnvProfile

AUTH_AUTO = fs_session_core.AUTH_AUTO
AUTH_WEBKIT = fs_session_core.AUTH_WEBKIT
AUTH_LOOPBACK = fs_session_core.AUTH_LOOPBACK
AUTH_MANUAL = fs_session_core.AUTH_MANUAL

ENV_BETA = fs_session_core.ENV_BETA
ENV_PROD = fs_session_core.ENV_PROD
DEFAULT_LOOPBACK_REDIRECT = fs_session_core.DEFAULT_LOOPBACK_REDIRECT

GLOBAL_SESSION = None
SESSION = None


def _try_import_webkit() -> tuple[bool, Any]:
    """Discover the optional embedded browser without requiring it on Windows."""
    if win():
        return False, None
    try:
        import gi as _gi

        _gi.require_version("WebKit2", "4.0")
        return True, import_module("gi.repository.WebKit2")
    except Exception:
        return False, None


class _StatusView(NamedTuple):
    """Keep each visible status label paired with its own indicator."""

    box: Gtk.Box
    dot: Gtk.DrawingArea
    label: Gtk.Label


class FSStatusIndicator:
    DOT_SIZE = 12

    def __init__(self) -> None:
        """Start disconnected until the current session reports its state."""
        self._state = "DISCONNECTED"
        self._detail = ""
        self._http: int | None = None
        self._views: list[_StatusView] = []
        self._window: Gtk.Window | None = None

    def create_widget(self) -> Gtk.Widget:
        dot = Gtk.DrawingArea()
        dot.set_size_request(self.DOT_SIZE, self.DOT_SIZE)
        dot.connect("draw", self.cb_draw)

        label = Gtk.Label(label=_("FamilySearch: disconnected"))
        label.set_xalign(0.0)
        label.set_line_wrap(True)
        label.set_max_width_chars(52)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_border_width(6)
        box.pack_start(dot, False, False, 0)
        box.pack_start(label, True, True, 0)

        view = _StatusView(box, dot, label)
        self._views.append(view)

        def cb_cleanup(*_args: object) -> None:
            """Release destroyed indicators without affecting any other window."""
            if view in self._views:
                self._views.remove(view)

        box.connect("destroy", cb_cleanup)
        self._apply_to_view(view)
        return box

    def show_window(self, parent: Gtk.Window | None = None) -> None:
        """Present a resizable connection status window."""
        if self._window is not None:
            self._window.present()
            return

        win_ = Gtk.Window(title=_("FamilySearch Connection"))
        win_.set_default_size(360, 70)
        win_.add(self.create_widget())
        try:
            win_.set_keep_above(True)
        except Exception:
            pass
        if parent is not None:
            try:
                win_.set_transient_for(parent)
            except Exception:
                pass
        win_.connect("destroy", lambda *_: setattr(self, "_window", None))
        win_.show_all()
        self._window = win_

    def set(self, state: str, detail: str = "", http: int | None = None) -> None:
        """Update every view of the active connection."""
        self._state = state
        self._detail = detail or ""
        self._http = http
        for view in list(self._views):
            self._apply_to_view(view)

    def _apply_to_view(self, view: _StatusView) -> None:
        """Expose the status as wrapping text as well as colour."""
        box, dot, label = view

        extra = ""
        if self._http is not None:
            extra = f" (HTTP {self._http})"
        elif self._detail:
            extra = f" ({self._detail})"

        pretty = (self._state or "").lower().replace("_", " ")
        label.set_text(_("FamilySearch: %s") % (pretty + extra))

        tip = self._detail
        if self._http is not None and self._detail:
            tip = f"HTTP {self._http}: {self._detail}"
        box.set_tooltip_text(tip or None)

        dot.queue_draw()

    def _state_color(self) -> tuple[float, float, float]:
        """Choose the secondary colour cue for a connection state."""
        s = (self._state or "").upper()
        if s in ("CONNECTED", "API_OK"):
            return (0.20, 0.70, 0.25)
        if s in (
            "PROBING",
            "LOGGING_IN",
            "AUTHORIZING",
            "EXCHANGING_TOKEN",
            "AWAITING_BROWSER",
        ):
            return (0.95, 0.70, 0.15)
        if s in ("TOKEN_ACQUIRED", "AUTH_CODE_RECEIVED"):
            return (0.20, 0.55, 0.90)
        if s in ("ERROR", "API_FAIL"):
            return (0.85, 0.20, 0.20)
        return (0.55, 0.55, 0.55)

    def cb_draw(self, widget: Gtk.DrawingArea, cr: Any) -> bool:
        """Draw the connection indicator on the provided Cairo context."""
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        r = min(w, h) / 2.0 - 1.0
        cx = w / 2.0
        cy = h / 2.0

        rr, gg, bb = self._state_color()
        cr.set_source_rgb(rr, gg, bb)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()

        cr.set_source_rgba(0, 0, 0, 0.25)
        cr.set_line_width(1.0)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        return False


class Session(fs_session_core.Session):
    status_indicator: FSStatusIndicator
    _status_state: str
    _status_detail: str
    _status_http: int | None

    def release_credentials(self) -> None:
        """Drop GUI aliases after the core invalidates an authentication context."""
        super().release_credentials()
        global GLOBAL_SESSION, SESSION
        if GLOBAL_SESSION is self:
            GLOBAL_SESSION = None
        if SESSION is self:
            SESSION = None
        if Session._shared is self:
            Session._shared = None
        if Session._last_instance is self:
            Session._last_instance = None

    def __init__(self, server: int = 0, app_key: str = "", redirect: str = ""):
        super().__init__(server=server, app_key=app_key, redirect=redirect)

        self.status_indicator = FSStatusIndicator()
        self._set_status(
            getattr(self, "_status_state", "DISCONNECTED"),
            getattr(self, "_status_detail", ""),
            getattr(self, "_status_http", None),
        )

        global GLOBAL_SESSION, SESSION
        GLOBAL_SESSION = self
        SESSION = self
        try:
            Session._shared = self
            Session._last_instance = self
        except Exception:
            pass

        if os.environ.get("GRAMPS_FS_SHOW_STATUS", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            try:
                self.status_indicator.show_window(parent=self._get_parent_window())
            except Exception as e:
                fs_session_core._dbg(
                    f"status window: failed to show: {type(e).__name__}"
                )

    def _get_parent_window(self) -> Gtk.Window | None:
        try:
            wins = [
                window
                for window in Gtk.Window.list_toplevels()
                if isinstance(window, Gtk.Window)
            ]
            for window in wins:
                try:
                    if window.get_visible():
                        return window
                except Exception:
                    continue
            return wins[0] if wins else None
        except Exception:
            return None

    def get_status_widget(self) -> Gtk.Widget:
        return self.status_indicator.create_widget()

    def _set_status(
        self, state: str, detail: str = "", http: int | None = None
    ) -> None:
        """Only display the latest state on the GTK thread."""
        self._status_state = state
        self._status_detail = detail or ""
        self._status_http = http
        fs_session_core._dbg(f"status: {state} http={http}")
        if threading.current_thread() is threading.main_thread():
            self.cb_update_status()
        else:
            GLib.idle_add(self.cb_update_status)

    def cb_update_status(self) -> bool:
        """Do not replay queued details from a previous login after sign-out."""
        self.status_indicator.set(
            self._status_state, self._status_detail, self._status_http
        )
        return False

    def _iterate_ui_events(self) -> None:
        try:
            while Gtk.events_pending():
                Gtk.main_iteration()
        except Exception:
            pass

    def _supports_embedded_webkit(self) -> bool:
        has_webkit, _webkit = _try_import_webkit()
        return bool((not win()) and has_webkit)

    def _maybe_show_tools_window(self) -> None:
        try:
            val = os.environ.get("GRAMPS_FS_SHOW_TOOLS", "").strip().lower()
            if val in ("0", "false", "no", "off"):
                return
        except Exception:
            pass
        if getattr(self, "_tools_window_shown", False):
            return
        self._tools_window_shown = True

        def cb_open() -> bool:
            """Open tools only while the initiating session remains connected."""
            if not self.connected or not self.authentication_current():
                self._tools_window_shown = False
                return False
            try:
                from .tools_window import present_tools_window

                present_tools_window(self)
            except Exception as e:
                fs_session_core._dbg(
                    f"tools window: failed to open: {type(e).__name__}"
                )
            return False

        try:
            GLib.idle_add(cb_open)
        except Exception:
            self._tools_window_shown = False

    def _print_browser_url(self, url: str) -> None:
        """Offer a keyboard-accessible manual link rather than printing a login URL."""
        dialog = Gtk.Dialog(
            title=_("Sign in to FamilySearch"),
            transient_for=self._get_parent_window(),
            modal=True,
        )
        dialog.add_button(_("_Continue"), Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(16)
        box.set_spacing(10)
        link = Gtk.LinkButton.new_with_label(
            url, _("Open the FamilySearch sign-in page")
        )
        link.set_tooltip_text(_("Open sign-in in your browser"))
        box.add(link)
        message = Gtk.Label(
            label=_(
                "After approving access in your browser, return here and choose Continue."
            )
        )
        message.set_line_wrap(True)
        message.set_max_width_chars(46)
        box.add(message)
        dialog.show_all()
        link.grab_focus()
        run: Callable[[], int] = dialog.run
        try:
            run()
        finally:
            dialog.destroy()

    def _prompt_for_auth_code(self, auth_url: str) -> str:
        """Request a masked code or a complete, state-checked callback."""
        dlg = Gtk.Dialog(
            title=_("FamilySearch: Paste authorisation code"),
            transient_for=self._get_parent_window(),
            modal=True,
        )
        dlg.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        dlg.add_button(_("_Continue"), Gtk.ResponseType.OK)

        box = dlg.get_content_area()
        box.set_border_width(10)
        box.set_spacing(10)

        msg = _(
            "After approving access in your browser, paste the authorisation code "
            "or the full redirect URL."
        )
        lab = Gtk.Label(label=msg)
        lab.set_xalign(0.0)
        lab.set_line_wrap(True)
        lab.set_max_width_chars(46)

        entry = Gtk.Entry()
        entry.set_visibility(False)
        entry.set_activates_default(True)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        prompt = Gtk.Label.new_with_mnemonic(_("Authorisation _code or redirect URL"))
        prompt.set_xalign(0.0)
        prompt.set_mnemonic_widget(entry)
        dlg.set_default_response(Gtk.ResponseType.OK)

        box.pack_start(lab, False, False, 0)
        box.pack_start(prompt, False, False, 0)
        box.pack_start(entry, False, False, 0)
        dlg.show_all()
        entry.grab_focus()
        run: Callable[[], int] = dlg.run
        try:
            resp = run()
            text = entry.get_text().strip() if resp == Gtk.ResponseType.OK else ""
        finally:
            entry.set_text("")
            dlg.destroy()

        if resp != Gtk.ResponseType.OK:
            self._set_status("ERROR", "Manual login cancelled")
            return ""

        params = fs_session_core._extract_redirect_params_from_text(text)
        if text.lower().startswith(
            ("http://", "https://")
        ) and not self._validate_oauth_state(params):
            return ""
        if "error" in params or "error_description" in params:
            self._set_status("ERROR", "The provider declined authorisation")
            return ""

        return (params.get("code", "") or "").strip()

    def _close_auth_window(self) -> None:
        win_ = getattr(self, "_auth_win", None)
        if win_ is not None:
            try:
                setattr(self, "_closing_auth_window", True)
                win_.destroy()
            except Exception:
                pass
            finally:
                setattr(self, "_closing_auth_window", False)
        setattr(self, "_auth_win", None)

    def capture_redirect_uri(self, uri: str, expected_state: str) -> None:
        """Capture a callback without exposing provider-controlled diagnostics."""
        try:
            values = fs_session_core._extract_redirect_params_from_text(uri)
            state = values.get("state", "")
            if expected_state and state != expected_state:
                self._oauth_error = "State mismatch (possible stale/duplicate redirect)"
                self._oauth_code = ""
                fs_session_core._dbg("auth ui: state mismatch")
                return
            if "error" in values or "error_description" in values:
                self._oauth_error = "The provider declined authorisation"
                self._oauth_code = ""
            else:
                self._oauth_code = values.get("code", "")
                self._oauth_error = ""
            fs_session_core._dbg(
                f"auth ui: captured code_present={bool(self._oauth_code)} "
                f"error_present={bool(self._oauth_error)}"
            )
        except (ValueError, TypeError):
            self._oauth_error = "Invalid authorisation response"
            self._oauth_code = ""

    def _open_auth_ui(
        self, auth_url: str, capture_code: bool = False, expected_state: str = ""
    ) -> bool:
        has_webkit, WebKit2 = _try_import_webkit()
        if not has_webkit or WebKit2 is None:
            return False
        if win():
            return False
        setattr(self, "_auth_ui_cancelled", False)

        win_ = Gtk.Window(title=_("FamilySearch Login"))
        win_.set_default_size(920, 920)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.pack_start(self.get_status_widget(), False, False, 0)

        web = WebKit2.WebView()
        try:
            settings = web.get_settings()
        except Exception:
            settings = None
        if settings is not None:
            try:
                settings.set_property("enable-smooth-scrolling", False)
            except Exception:
                pass
            try:
                settings.set_property("enable-webgl", False)
            except Exception:
                pass
            try:
                if hasattr(WebKit2, "HardwareAccelerationPolicy"):
                    settings.set_property(
                        "hardware-acceleration-policy",
                        WebKit2.HardwareAccelerationPolicy.NEVER,
                    )
            except Exception:
                pass
        sc = Gtk.ScrolledWindow()
        sc.add(web)
        outer.pack_start(sc, True, True, 0)
        win_.add(outer)

        def cb_shutdown() -> bool:
            """Disconnect WebKit signals before disposing of the browser."""
            try:
                web.stop_loading()
            except Exception:
                pass
            try:
                web.disconnect(decision_handler)
            except Exception:
                pass
            try:
                win_.destroy()
            except Exception:
                pass
            return False

        def cb_decide_policy(view: Any, decision: Any, decision_type: Any) -> bool:
            """Capture only the configured redirect, not a longer path prefix."""
            try:
                if decision_type not in (
                    WebKit2.PolicyDecisionType.NAVIGATION_ACTION,
                    WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION,
                ):
                    return False
                nav = decision.get_navigation_action()
                req = nav.get_request()
                uri = req.get_uri() or ""
                fs_session_core._dbg("auth ui: navigation policy received")
                if (
                    capture_code
                    and self.redirect
                    and urlparse(uri)[:4] == urlparse(self.redirect)[:4]
                ):
                    fs_session_core._dbg(
                        "auth ui: policy hit redirect uri (capturing code; ignoring navigation)"
                    )
                    self.capture_redirect_uri(uri, expected_state)
                    try:
                        decision.ignore()
                    except Exception:
                        pass
                    GLib.idle_add(cb_shutdown)
                    return True
                try:
                    decision.use()
                    return True
                except Exception:
                    return False
            except Exception:
                return False

        decision_handler = web.connect("decide-policy", cb_decide_policy)

        def cb_destroy(*args: object) -> None:
            """Distinguish closing the login window from successful capture."""
            try:
                if not getattr(self, "_closing_auth_window", False):
                    setattr(self, "_auth_ui_cancelled", True)
                if getattr(self, "_auth_win", None) is win_:
                    setattr(self, "_auth_win", None)
            except Exception:
                pass

        win_.connect("destroy", cb_destroy)
        setattr(self, "_auth_win", win_)
        win_.show_all()
        web.load_uri(auth_url)
        return True


def get_active_session() -> fs_session_core.Session | None:
    """Use the shared session without signing in or creating another one."""
    return fs_session_core.get_active_session()
