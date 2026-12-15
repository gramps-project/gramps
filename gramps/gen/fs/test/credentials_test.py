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
"""Use fictional secrets and isolated settings to protect the credential boundary."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType, SimpleNamespace
from typing import Any
import unittest
from unittest.mock import MagicMock, Mock, patch

import requests

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.errors import UnavailableError, ValidationError
from gramps.gen.fs import credentials, session as core
from gramps.gen.fs import lifecycle
from gramps.gen.fs.hints import review_history
from gramps.gen.utils.configmanager import ConfigManager


# -------------------------------------------------------------------------
# CredentialStorageTest
# -------------------------------------------------------------------------
class CredentialStorageTest(unittest.TestCase):
    """Verify migration, endpoint isolation and failure preservation without OS access."""

    def setUp(self) -> None:
        """Keep every setting and simulated vault entry inside this test."""
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "gramps.ini"
        self.configuration = ConfigManager(str(self.path))
        for key in (
            credentials.BASE_KEY,
            credentials.LEGACY_KEY,
            credentials.STORE_KEY,
            credentials.ENDPOINT_KEY,
        ):
            self.configuration.register(key, "")
        self.configuration.register("familysearch.enable", True)
        self.configuration.set(
            credentials.BASE_KEY, "https://middleware.example.invalid"
        )
        self.configuration.set(credentials.LEGACY_KEY, "fictional-old-code")
        credentials.bind_legacy_endpoint(self.configuration)
        self.configuration.save()
        self.original = self.path.read_bytes()
        self.values: dict[tuple[str, str], str] = {}
        self.backend = Mock()
        self.backend.set_password.side_effect = (
            lambda service, account, value: self.values.__setitem__(
                (service, account), value
            )
        )
        self.backend.get_password.side_effect = (
            lambda service, account: self.values.get((service, account))
        )
        self.backend.delete_password.side_effect = (
            lambda service, account: self.values.pop((service, account), None)
        )
        self.backend_patch = patch.object(
            credentials, "native_backend", return_value=self.backend
        )
        self.backend_patch.start()
        self.addCleanup(self.backend_patch.stop)
        env = patch.dict(
            os.environ,
            {
                "GRAMPS_FS_FOUNDATION_ACCESS_CODE": "",
                "GRAMPS_FS_FOUNDATION_BASE_URL": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_verified_migration_replaces_plaintext_and_keeps_other_settings(
        self,
    ) -> None:
        """Migration removes the plaintext only after secure round-trip verification."""
        credentials.store_access_code("fictional-new-code", self.configuration)
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("fictional-old-code", text)
        self.assertNotIn("fictional-new-code", text)
        self.assertEqual(
            credentials.resolve_access_code(self.configuration).value,
            "fictional-new-code",
        )
        self.assertEqual(self.configuration.get(credentials.LEGACY_KEY), "")
        restored = ConfigManager(str(self.path))
        restored.load()
        self.assertEqual(
            restored.get(credentials.STORE_KEY),
            self.configuration.get(credentials.STORE_KEY),
        )
        self.assertTrue(self.configuration.get("familysearch.enable"))

    def test_environment_overrides_storage_without_touching_it(self) -> None:
        """An explicit environment code must never be copied into the vault implicitly."""
        with patch.dict(
            os.environ, {"GRAMPS_FS_FOUNDATION_ACCESS_CODE": "fictional-env-code"}
        ):
            result = credentials.resolve_access_code(self.configuration)
        self.assertEqual(result.source, "environment")
        self.assertEqual(result.value, "fictional-env-code")
        self.assertNotIn("fictional-env-code", repr(result))
        self.backend.get_password.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_endpoint_change_cannot_retrieve_previous_secret(self) -> None:
        """A different server or base path must not receive another endpoint's code."""
        credentials.store_access_code("fictional-new-code", self.configuration)
        self.backend.reset_mock()
        for url in (
            "https://other.example.invalid",
            "https://middleware.example.invalid/other",
        ):
            with (
                self.subTest(url=url),
                patch.dict(os.environ, {"GRAMPS_FS_FOUNDATION_BASE_URL": url}),
            ):
                self.assertFalse(
                    credentials.resolve_access_code(self.configuration).value
                )
        self.backend.get_password.assert_not_called()

    def test_legacy_read_is_explicit_and_bound_to_configured_endpoint(self) -> None:
        """Existing plaintext remains usable with a warning until successful migration."""
        result = credentials.resolve_access_code(self.configuration)
        self.assertEqual(result.source, "legacy")
        self.assertTrue(result.warning)
        with patch.dict(
            os.environ,
            {"GRAMPS_FS_FOUNDATION_BASE_URL": "https://other.example.invalid"},
        ):
            self.assertFalse(credentials.resolve_access_code(self.configuration).value)
            with self.assertRaises(ValidationError):
                credentials.store_access_code("fictional-new-code", self.configuration)
        self.backend.set_password.assert_not_called()

    def test_editing_legacy_endpoint_neither_reuses_nor_migrates_its_code(self) -> None:
        """Preferences must not transfer an existing code to a replacement server."""
        self.configuration.set(credentials.BASE_KEY, "https://other.example.invalid")
        self.assertFalse(credentials.resolve_access_code(self.configuration).value)
        with self.assertRaises(ValidationError):
            credentials.store_access_code(
                "fictional-old-code", self.configuration, migrate=True
            )
        self.backend.set_password.assert_not_called()
        self.assertEqual(
            self.configuration.get(credentials.LEGACY_KEY), "fictional-old-code"
        )

    def test_unavailable_failed_or_mismatched_storage_preserves_legacy(self) -> None:
        """No backend failure or bad read-back can erase the only working credential."""
        for failure in ("missing", "write", "readback"):
            with self.subTest(failure=failure):
                self.backend.set_password.side_effect = (
                    RuntimeError("fictional-secret-in-error")
                    if failure == "write"
                    else lambda *args: None
                )
                self.backend.get_password.side_effect = None
                self.backend.get_password.return_value = "different-value"
                with patch.object(
                    credentials,
                    "native_backend",
                    side_effect=(
                        UnavailableError("locked") if failure == "missing" else None
                    ),
                    return_value=self.backend,
                ):
                    with self.assertRaises(UnavailableError) as error:
                        credentials.store_access_code(
                            "fictional-new-code", self.configuration
                        )
                self.assertNotIn("fictional-secret-in-error", str(error.exception))
                self.assertEqual(self.path.read_bytes(), self.original)
                self.assertEqual(
                    self.configuration.get(credentials.LEGACY_KEY), "fictional-old-code"
                )
                self.assertEqual(self.configuration.get(credentials.STORE_KEY), "")

    def test_swallowed_save_error_and_replace_failure_preserve_original_file(
        self,
    ) -> None:
        """A None return from save does not prove that a scrubbed file was written."""
        for target in ("save", "replace"):
            failure = (
                patch.object(self.configuration, "save", return_value=None)
                if target == "save"
                else patch.object(os, "replace", side_effect=PermissionError)
            )
            with self.subTest(target=target), failure:
                with self.assertRaises(UnavailableError):
                    credentials.store_access_code(
                        "fictional-new-code", self.configuration
                    )
            self.assertEqual(self.path.read_bytes(), self.original)
            self.assertEqual(
                self.configuration.get(credentials.LEGACY_KEY), "fictional-old-code"
            )
            self.assertFalse(self.values)
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_replacement_failure_keeps_the_previous_secure_code(self) -> None:
        """Unique vault entries protect the old secure credential until config commits."""
        credentials.store_access_code("fictional-first-code", self.configuration)
        first_file = self.path.read_bytes()
        with patch.object(os, "replace", side_effect=PermissionError):
            with self.assertRaises(UnavailableError):
                credentials.store_access_code(
                    "fictional-second-code", self.configuration
                )
        self.assertEqual(self.path.read_bytes(), first_file)
        self.assertEqual(
            credentials.resolve_access_code(self.configuration).value,
            "fictional-first-code",
        )

    def test_locked_or_missing_secure_store_does_not_fall_back_to_plaintext(
        self,
    ) -> None:
        """A configured secure record has an explicit unavailable state."""
        credentials.store_access_code("fictional-new-code", self.configuration)
        self.configuration.set(credentials.LEGACY_KEY, "fictional-obsolete-code")
        for failure in (None, RuntimeError("locked")):
            self.backend.get_password.side_effect = failure
            self.backend.get_password.return_value = None
            result = credentials.resolve_access_code(self.configuration)
            self.assertFalse(result.value)
            self.assertTrue(result.warning)

    def test_identity_does_not_read_the_vault_or_retain_plaintext(self) -> None:
        """Polling cached-session configuration must not unlock a keychain."""
        first = credentials.configuration_identity(self.configuration)
        self.configuration.set(credentials.LEGACY_KEY, "fictional-replacement")
        self.assertNotEqual(
            first, credentials.configuration_identity(self.configuration)
        )
        self.assertNotIn("fictional", repr(first))
        self.backend.get_password.assert_not_called()

    def test_endpoint_identity_rejects_credentials_and_remote_cleartext(self) -> None:
        """Secret scope is canonical and cannot contain a password or query token."""
        self.assertEqual(
            credentials.endpoint_identity("HTTPS://Example.invalid:443/api/"),
            "https://example.invalid/api",
        )
        self.assertEqual(
            credentials.endpoint_identity("http://127.0.0.1:5000/"),
            "http://127.0.0.1:5000",
        )
        for url in (
            "https://user:secret@example.invalid",
            "https://example.invalid?token=secret",
            "https://example.invalid/#secret",
            "http://example.invalid",
            "not a URL",
        ):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                credentials.endpoint_identity(url)


# -------------------------------------------------------------------------
# NativeBackendSelectionTest
# -------------------------------------------------------------------------
class NativeBackendSelectionTest(unittest.TestCase):
    """Never select a plaintext keyring plugin from global user configuration."""

    def test_platform_backends_are_explicit(self) -> None:
        """Only the supported OS store classes may be instantiated."""
        for platform, module, name in (
            ("win32", "Windows", "WinVaultKeyring"),
            ("darwin", "macOS", "Keyring"),
            ("linux", "SecretService", "Keyring"),
        ):
            backend = Mock(priority=1)
            factory = Mock(return_value=backend)
            with (
                self.subTest(platform=platform),
                patch.object(sys, "platform", platform),
                patch.object(
                    credentials,
                    "import_module",
                    return_value=SimpleNamespace(**{name: factory}),
                ) as load,
            ):
                self.assertIs(credentials.native_backend(), backend)
                load.assert_called_once_with("keyring.backends." + module)

    def test_unsupported_platform_and_unavailable_backend_fail_closed(self) -> None:
        """Unsupported and locked stores cannot choose an alternative file backend."""
        with (
            patch.object(sys, "platform", "unsupported"),
            self.assertRaises(UnavailableError),
        ):
            credentials.native_backend()
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(credentials, "import_module", side_effect=ImportError),
            self.assertRaises(UnavailableError),
        ):
            credentials.native_backend()


# -------------------------------------------------------------------------
# AuthenticationSecretsTest
# -------------------------------------------------------------------------
class AuthenticationSecretsTest(unittest.TestCase):
    """Exercise auth diagnostics with secret sentinels and no network."""

    def setUp(self) -> None:
        """Create a core session with an isolated fictional credential result."""
        with patch.object(
            core,
            "resolve_access_code",
            return_value=credentials.AccessCode("fictional-code", "secure"),
        ):
            self.session = core.Session()
        self.addCleanup(core.release_session, self.session)
        self.session.auth_provider = "direct"
        self.secret = "SENTINEL-private-token-and-code"

    def test_api_headers_are_owned_by_each_request(self) -> None:
        """A reusable or immutable mapping must not acquire service credentials."""
        self.session.access_token = "fictional-direct"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        self.session.foundation_session_token = "fictional-proxy"
        original = {"Accept": "application/json", "X-Request": "fictional"}
        for provider, token in (
            ("direct", "fictional-direct"),
            ("foundation", "fictional-proxy"),
        ):
            self.session.auth_provider = provider
            for headers in (dict(original), MappingProxyType(original), None):
                with (
                    self.subTest(provider=provider, kind=type(headers).__name__),
                    patch.object(
                        requests.Session, "get", return_value=Mock(status_code=200)
                    ) as request,
                ):
                    self.session.get(b"platform/users/current", headers=headers)
                    sent = request.call_args.kwargs["headers"]
                    self.assertEqual(sent["authorization"], "Bearer " + token)
                    self.assertEqual(
                        "x-gramps-access-code" in sent, provider == "foundation"
                    )
                    self.assertTrue(
                        request.call_args.args[0].endswith("/platform/users/current")
                    )
                    if headers is not None:
                        self.assertEqual(headers, original)
                        self.assertEqual(sent["Accept"], "application/json")
                    self.assertIsNotNone(request.call_args.kwargs["timeout"])

    def test_status_and_transport_diagnostics_omit_request_details(self) -> None:
        """Paths, queries, provider messages and callback details stay out of logs."""
        url = "platform/persons/" + self.secret + "?name=" + self.secret
        with patch.object(core, "_dbg") as debug:
            self.session._set_status("ERROR", self.secret, 500)
            with patch.object(
                requests.Session,
                "get",
                side_effect=requests.RequestException(self.secret),
            ):
                self.assertIsNone(self.session.get_jsonurl(url))
            for status in (302, 401, 403, 500):
                response = requests.Response()
                response.status_code = status
                response._content = b""
                with patch.object(requests.Session, "get", return_value=response):
                    self.assertIsNone(self.session.get_jsonurl(url))
            self.assertNotIn(self.secret, str(debug.call_args_list))
            self.assertIn("500", str(debug.call_args_list))

    def test_direct_grants_are_validated_before_replacing_any_token(self) -> None:
        """Reject error, redirect and malformed grants without mixing sessions."""
        self.session.app_key = "fictional-app"
        self.session.access_token = "old-access"
        self.session.refresh_token = "old-refresh"
        self.session.id_token = "old-id"
        for status, fields in (
            (302, {}),
            (401, {}),
            (200, {"access_token": 42}),
            (200, {"access_token": "bad\nvalue"}),
            (200, {"refresh_token": []}),
            (200, {"id_token": {}}),
            (200, {"error": "failed"}),
        ):
            response = Mock(status_code=status)
            response.json.return_value = {"access_token": "new-access", **fields}
            with (
                self.subTest(status=status, fields=fields),
                patch.object(requests.Session, "post", return_value=response) as post,
                patch.object(self.session, "probe_api") as probe,
            ):
                self.assertFalse(self.session.get_token("fictional-code"))
                self.assertFalse(self.session.refresh_access_token())
                self.assertEqual(self.session.access_token, "old-access")
                self.assertEqual(self.session.refresh_token, "old-refresh")
                self.assertEqual(self.session.id_token, "old-id")
                probe.assert_not_called()
                for call in post.call_args_list:
                    self.assertFalse(call.kwargs["allow_redirects"])
                    self.assertIsNotNone(call.kwargs["timeout"])

    def test_middleware_grants_cannot_switch_login_or_follow_redirects(self) -> None:
        """A status or refresh response must belong to the requested login."""
        self.session.auth_provider = "foundation"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        self.session.foundation_login_id = "login-a"
        self.session.foundation_session_token = "old-session"
        for status, fields in (
            (307, {}),
            (403, {}),
            (200, {"login_id": "login-b"}),
            (200, {"foundation_session_token": ["invalid"]}),
            (200, {"error": "failed"}),
        ):
            response = Mock(status_code=status)
            response.json.return_value = {
                "login_id": "login-a",
                "foundation_session_token": "new-session",
                "status": "approved",
                **fields,
            }
            with (
                self.subTest(status=status, fields=fields),
                patch.object(requests.Session, "get", return_value=response) as get,
                patch.object(requests.Session, "post", return_value=response) as post,
                patch.object(self.session, "probe_api") as probe,
            ):
                self.assertFalse(self.session.get_token("login-a"))
                self.assertFalse(self.session.refresh_access_token())
                self.assertEqual(self.session.foundation_session_token, "old-session")
                self.assertIsNone(self.session.access_token)
                probe.assert_not_called()
                for request in (get, post):
                    self.assertFalse(request.call_args.kwargs["allow_redirects"])
                    self.assertIsNotNone(request.call_args.kwargs["timeout"])

    def test_direct_token_error_and_invalid_json_are_not_logged(self) -> None:
        """Neither raw error fields nor exception messages enter auth logs or status."""
        for malformed in (False, True):
            response = Mock(status_code=400, text=self.secret)
            response.json.return_value = {
                "error": self.secret,
                "error_description": self.secret,
            }
            if malformed:
                response.json.side_effect = ValueError(self.secret)
            with (
                self.subTest(malformed=malformed),
                patch.object(requests.Session, "post", return_value=response),
                patch.object(core, "_dbg") as debug,
                patch.object(self.session, "_set_status") as status,
            ):
                self.assertFalse(self.session.get_token("fictional-auth-code"))
                self.assertNotIn(
                    self.secret, str(debug.call_args_list) + str(status.call_args_list)
                )

    def test_successful_token_exchange_still_retains_returned_tokens(self) -> None:
        """Removing response diagnostics must not alter the legitimate success path."""
        response = Mock(status_code=200)
        response.json.return_value = {
            "access_token": "fictional-access-token",
            "refresh_token": "fictional-refresh-token",
        }
        with (
            patch.object(requests.Session, "post", return_value=response),
            patch.object(self.session, "probe_api", return_value=True),
        ):
            self.assertTrue(self.session.get_token("fictional-auth-code"))
        self.assertEqual(self.session.access_token, "fictional-access-token")
        self.assertEqual(self.session.refresh_token, "fictional-refresh-token")

    def test_refresh_failure_and_oauth_callback_do_not_echo_secrets(self) -> None:
        """Refresh responses and callback mappings are alternate copies of credentials."""
        self.session.refresh_token = "fictional-refresh-token"
        response = Mock(status_code=400, text=self.secret)
        response.json.return_value = {"message": self.secret}
        with (
            patch.object(requests.Session, "post", return_value=response),
            patch.object(core, "_dbg") as debug,
            patch.object(self.session, "_set_status") as status,
        ):
            self.assertFalse(self.session._refresh_direct_access_token())
            self.session.listener = Mock(
                result={"error": self.secret, "code": self.secret}, error=None
            )
            self.session.listener.is_alive.return_value = False
            self.assertEqual(self.session.listen(), "")
            self.assertNotIn(
                self.secret, str(debug.call_args_list) + str(status.call_args_list)
            )

    def test_logout_clears_residual_codes_and_identity(self) -> None:
        """Authorisation codes and errors must not survive a local sign-out."""
        self.session._oauth_code = self.secret
        self.session._oauth_error = self.secret
        self.session.username = "fictional-user"
        self.session.access_token = self.secret
        self.session.begin_logout()
        self.assertFalse(self.session._oauth_code)
        self.assertFalse(self.session._oauth_error)
        self.assertFalse(self.session.username)
        self.assertIsNone(self.session.access_token)

    def test_middleware_errors_do_not_echo_response_or_exception_secrets(self) -> None:
        """Start, status and refresh failures retain local, non-secret diagnostics."""
        self.session.auth_provider = "foundation"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        self.session.foundation_login_id = "fictional-login"
        self.session.foundation_session_token = "fictional-session"
        for malformed in (False, True):
            response = Mock(status_code=400, text=self.secret)
            response.json.return_value = {"message": self.secret, "error": self.secret}
            if malformed:
                response.json.side_effect = ValueError(self.secret)
            with (
                self.subTest(malformed=malformed),
                patch.object(requests.Session, "post", return_value=response),
                patch.object(requests.Session, "get", return_value=response),
                patch.object(core, "_dbg") as debug,
                patch.object(self.session, "_set_status") as status,
            ):
                self.assertFalse(self.session._refresh_foundation_access_token())
                self.assertFalse(self.session._poll_foundation_login("fictional", 1, 1))
                self.assertFalse(self.session._authorize_via_foundation("manual"))
                self.assertNotIn(
                    self.secret, str(debug.call_args_list) + str(status.call_args_list)
                )

    def test_successful_middleware_login_keeps_approved_session(self) -> None:
        """Secure diagnostics preserve successful approval and session-token use."""
        self.session.auth_provider = "foundation"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        started = Mock(status_code=200)
        started.json.return_value = {
            "login_id": "fictional-login",
            "browser_url": "https://middleware.example.invalid/login",
        }
        approved = Mock(status_code=200)
        approved.json.return_value = {
            "status": "approved",
            "login_id": "fictional-login",
            "foundation_session_token": "fictional-session-token",
        }
        with (
            patch.object(requests.Session, "post", return_value=started),
            patch.object(requests.Session, "get", return_value=approved),
            patch.object(self.session, "_launch_foundation_login_ui"),
            patch.object(self.session, "probe_api", return_value=True),
        ):
            login_id = self.session._authorize_via_foundation("manual")
            self.assertEqual(login_id, "fictional-login")
            self.assertTrue(self.session._get_token_via_foundation(login_id))
        self.assertEqual(self.session.access_token, "fictional-session-token")

    def test_changed_configuration_invalidates_shared_session_immediately(self) -> None:
        """An open comparison cannot keep authenticated state after settings change."""
        previous = config.get("familysearch.app-key")
        self.addCleanup(config.set, "familysearch.app-key", previous)
        self.session.access_token = "fictional-token"
        config.set("familysearch.app-key", "fictional-changed-app-key")
        self.assertIsNone(self.session.access_token)
        self.assertIsNot(core.get_active_session(), self.session)
        self.assertFalse(self.session.foundation_access_code)
        with patch.object(requests.Session, "post") as post:
            self.assertFalse(self.session.authorize())
            self.assertFalse(self.session.get_token("stale-code"))
            post.assert_not_called()

    def test_pending_middleware_approval_cannot_restore_changed_credentials(
        self,
    ) -> None:
        """Settings changed during an outstanding request invalidate its response."""
        self.session.auth_provider = "foundation"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        response = Mock(status_code=200)
        response.json.return_value = {
            "status": "approved",
            "foundation_session_token": "stale-token",
            "login_id": "old-login",
        }
        previous = config.get("familysearch.app-key")
        self.addCleanup(config.set, "familysearch.app-key", previous)

        def pending(*args: object, **kwargs: object) -> Mock:
            """Change settings before returning the former endpoint's reply."""
            config.set("familysearch.app-key", "changed-during-approval")
            return response

        with patch.object(requests.Session, "get", side_effect=pending):
            self.assertFalse(self.session._get_token_via_foundation("old-login"))
        self.assertIsNone(self.session.access_token)

    def test_profile_environment_changes_invalidate_retained_session(self) -> None:
        """Per-environment keys and explicit environment changes are not cached away."""
        for variable in (
            "GRAMPS_FS_ENV",
            "GRAMPS_FS_BETA_APP_KEY",
            "GRAMPS_FS_PROD_REDIRECT",
        ):
            with (
                self.subTest(variable=variable),
                patch.dict(os.environ, {variable: "fictional-change"}),
            ):
                self.assertNotEqual(
                    self.session.configuration_identity,
                    credentials.configuration_identity(),
                )

    def test_loopback_callback_is_bounded_and_does_not_log_parameters(self) -> None:
        """Exercise the listener without binding a port or opening a browser."""
        for target, accepted in (
            ("/return?code=fictional&state=expected", True),
            ("/other?code=fictional&state=expected", False),
            ("/return?code=one&code=two&state=expected", False),
            ("/return?code=fictional&state=one&state=two", False),
        ):
            listener = core.Listener("127.0.0.1", 57938, "/return")
            connection = MagicMock()
            connection.recv.return_value = (
                f"GET {target}&name={self.secret} HTTP/1.1\r\n\r\n".encode()
            )
            with (
                self.subTest(target=target),
                patch("socket.socket") as factory,
                patch.object(core, "_dbg") as debug,
            ):
                factory.return_value.__enter__.return_value.accept.return_value = (
                    connection,
                    (self.secret, 1),
                )
                listener.run()
                connection.settimeout.assert_called_once()
                self.assertEqual(listener.error is None, accepted)
                self.assertEqual(bool(listener.result.get("code")), accepted)
                self.assertNotIn(self.secret, str(debug.call_args_list))

    def test_middleware_login_rejects_invalid_launch_details(self) -> None:
        """Invalid routes and unexpected browser commands never reach the desktop."""
        self.session.auth_provider = "foundation"
        self.session.foundation_base_url = "https://middleware.example.invalid"
        for status, fields in (
            (307, {}),
            (200, {"browser_url": "file:///fictional"}),
            (200, {"poll_interval": "NaN"}),
            (200, {"login_id": ["invalid"]}),
        ):
            started = Mock(status_code=status)
            started.json.return_value = {
                "login_id": "fictional",
                "browser_url": "https://middleware.example.invalid/login",
                **fields,
            }
            with (
                self.subTest(status=status, fields=fields),
                patch.object(requests.Session, "post", return_value=started) as post,
                patch.object(self.session, "_launch_foundation_login_ui") as launch,
                patch.object(self.session, "_poll_foundation_login") as poll,
            ):
                self.assertFalse(self.session._authorize_via_foundation("manual"))
                self.assertFalse(post.call_args.kwargs["allow_redirects"])
                self.assertIsNotNone(post.call_args.kwargs["timeout"])
                launch.assert_not_called()
                poll.assert_not_called()

    def test_middleware_redirect_cannot_forward_the_access_code(self) -> None:
        """Exercise requests' actual redirect machinery with an in-memory adapter."""
        seen: list[str] = []

        class RedirectAdapter(requests.adapters.BaseAdapter):
            """Respond locally without opening a network connection."""

            def send(
                self,
                request: requests.PreparedRequest,
                *args: object,
                **kwargs: object,
            ) -> requests.Response:
                """Record attempts and offer a redirect to a different endpoint."""
                seen.append(str(request.url))
                response = requests.Response()
                response.status_code = 302
                response.headers["Location"] = "https://other.example.invalid/collect"
                response._content = b""
                response.url = str(request.url)
                response.request = request
                return response

            def close(self) -> None:
                """No resources are held by the synthetic adapter."""

        self.session.mount("https://", RedirectAdapter())
        response = self.session.post(
            "https://middleware.example.invalid/login",
            headers={"x-gramps-access-code": "fictional-code"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(seen, ["https://middleware.example.invalid/login"])
        seen.clear()
        self.session.access_token = "fictional-bearer"
        self.session.api_url = "https://api.example.invalid"
        self.session.trust_env = False
        response = self.session.get("platform/users/current", allow_redirects=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(seen, ["https://api.example.invalid/platform/users/current"])


# -------------------------------------------------------------------------
# AccountIdentityTest
# -------------------------------------------------------------------------
class AccountIdentityTest(unittest.TestCase):
    """Keep account-bound review history private using fictional provider replies."""

    def setUp(self) -> None:
        """Create a disconnected fixture; never load credentials or send requests."""
        with patch.object(
            core, "resolve_access_code", return_value=credentials.AccessCode("", "none")
        ):
            self.session = core.Session()
        self.addCleanup(core.release_session, self.session)
        self.session.auth_provider = "direct"
        self.session.access_token = "fictional-token"
        self.session.app_key = "fictional-key"
        self.session.refresh_token = "fictional-refresh-token"
        self.response = Mock(status_code=200)
        self.response.json.return_value = {
            "users": [
                {
                    "id": "cis.FICTIONAL.A",
                    "displayName": "Fictional researcher",
                    "personId": "PERSON-1",
                    "treeUserId": "CONTRIBUTOR-1",
                    "email": "private@example.invalid",
                    "helperAccessPin": "private-pin",
                }
            ]
        }

    def probe(self) -> bool:
        """Pass one synthetic response through the actual probe and parser."""
        with patch.object(self.session, "get", return_value=self.response) as request:
            result = self.session.probe_api()
        request.assert_called_once_with("platform/users/current", timeout=(5, 15))
        return result

    def test_verified_identity_excludes_person_contributor_and_private_fields(
        self,
    ) -> None:
        """Only the authenticated User ID and display label survive parsing."""
        self.assertTrue(self.probe())
        identity = self.session.account_identity
        self.assertIsNotNone(identity)
        assert identity is not None
        self.assertEqual(identity.identifier, "cis.FICTIONAL.A")
        self.assertEqual(identity.label, "Fictional researcher")
        self.assertNotIn("private", str(vars(identity)))
        self.assertNotIn("PERSON-1", str(vars(identity)))
        self.assertNotIn(identity.identifier, repr(identity))

    def test_unknown_or_ambiguous_identity_never_uses_email_or_other_ids(self) -> None:
        """An HTTP success can lack usable account identity without inventing one."""
        payload: Any
        for payload in (
            None,
            [],
            {},
            {"users": []},
            {"users": [{"id": "one"}, {"id": "two"}]},
            {"users": [{"id": 1}]},
            {"users": [{"id": "\nmalformed"}]},
            {"users": [{"email": "same@example.invalid", "personId": "PERSON-1"}]},
            {"users": [{"treeUserId": "CONTRIBUTOR-1"}]},
        ):
            with self.subTest(payload=payload):
                self.response.json.return_value = payload
                self.session.username = "same@example.invalid"
                self.assertTrue(self.probe())
                self.assertIsNone(self.session.account_identity)
        self.response.json.side_effect = ValueError("private payload")
        self.assertTrue(self.probe())
        self.assertIsNone(self.session.account_identity)

    def test_same_account_rename_preserves_context_but_account_switch_invalidates(
        self,
    ) -> None:
        """Review epochs change for different authenticated IDs, never display names."""
        self.assertTrue(self.probe())
        epoch = self.session.authorization_epoch
        generation = lifecycle.generation
        self.response.json.return_value["users"][0][
            "displayName"
        ] = "Renamed researcher"
        self.assertTrue(self.probe())
        self.assertEqual(self.session.authorization_epoch, epoch)
        self.assertEqual(lifecycle.generation, generation)
        self.response.json.return_value["users"][0]["id"] = "cis.FICTIONAL.B"
        self.assertTrue(self.probe())
        self.assertGreater(self.session.authorization_epoch, epoch)
        self.assertGreater(lifecycle.generation, generation)
        self.assertFalse(self.session.authentication_current(epoch))

    def test_signout_profile_reset_and_release_clear_identity(self) -> None:
        """Retained session references cannot reveal a previous signed-in account."""
        for clear in (
            self.session.begin_logout,
            lambda: self.session._apply_profile(self.session._profile),
            self.session.release_credentials,
        ):
            self.session.access_token = "fictional-token"
            self.assertTrue(self.probe())
            clear()
            self.assertIsNone(self.session.account_identity)

    def test_late_response_decode_and_exception_cannot_restore_signed_out_state(
        self,
    ) -> None:
        """Check authorisation after transport and after decoding, including errors."""
        for stage in ("request", "decode", "error"):
            with self.subTest(stage=stage):
                self.session.access_token = "fictional-token"
                self.response.json.side_effect = None

                def cb_logout(*args: object, **kwargs: object) -> object:
                    """Sign out while an earlier connection check is in flight."""
                    self.session.begin_logout()
                    if stage == "error":
                        raise requests.ConnectionError("private response")
                    return (
                        self.response
                        if stage == "request"
                        else {"users": [{"id": "old"}]}
                    )

                if stage == "decode":
                    self.response.json.side_effect = cb_logout
                with patch.object(
                    self.session,
                    "get",
                    side_effect=cb_logout if stage != "decode" else None,
                    return_value=self.response,
                ):
                    self.assertFalse(self.session.probe_api())
                self.assertFalse(self.session.connected)
                self.assertIsNone(self.session.account_identity)
                self.assertEqual(self.session.last_probe_detail, "Logged out")

    def test_failed_probe_retires_prior_identity(self) -> None:
        """A denied or undecodable reply cannot keep claiming the earlier account."""
        self.assertTrue(self.probe())
        epoch = self.session.authorization_epoch
        self.response.status_code = 403
        self.assertFalse(self.probe())
        self.assertIsNone(self.session.account_identity)
        self.assertGreater(self.session.authorization_epoch, epoch)

    def test_direct_and_middleware_probe_routes_preserve_response_contract(
        self,
    ) -> None:
        """Both transports authenticate the same User resource without real network."""
        for provider in ("direct", "foundation"):
            with self.subTest(provider=provider):
                self.session.auth_provider = provider
                self.session.foundation_base_url = "https://middleware.example.invalid"
                self.session.foundation_access_code = "fictional-code"
                self.session.foundation_session_token = "fictional-session"
                with patch.object(
                    requests.Session, "get", return_value=self.response
                ) as request:
                    self.assertTrue(self.session.probe_api())
                url = request.call_args.args[0]
                self.assertIn("platform/users/current", url)
                self.assertEqual(
                    "middleware.example.invalid" in url, provider == "foundation"
                )
                assert self.session.account_identity is not None
                self.assertEqual(
                    self.session.account_identity.identifier, "cis.FICTIONAL.A"
                )

    def test_refreshed_token_checks_account_before_retrying_original_request(
        self,
    ) -> None:
        """An account-changing refresh invalidates review and never retries its write."""
        self.assertTrue(self.probe())
        expired = Mock(status_code=401)
        refreshed = Mock(status_code=200)
        refreshed.json.return_value = {"access_token": "fictional-refreshed"}
        for identifier, retries in (("cis.FICTIONAL.A", 3), ("cis.FICTIONAL.B", 2)):
            with self.subTest(identifier=identifier):
                self.response.json.return_value["users"][0]["id"] = identifier
                with (
                    patch.object(requests.Session, "post", return_value=refreshed),
                    patch.object(
                        requests.Session,
                        "get",
                        side_effect=[expired, self.response, Mock(status_code=200)],
                    ) as request,
                ):
                    headers = {"Authorization": "Bearer fictional-token"}
                    result = self.session.get(
                        "platform/tree/persons/FICTIONAL-1", headers=headers
                    )
                self.assertEqual(request.call_count, retries)
                self.assertEqual(result.status_code, 200 if retries == 3 else 401)
                self.assertEqual(headers, {"Authorization": "Bearer fictional-token"})
                if retries == 3:
                    self.assertEqual(
                        request.call_args.kwargs["headers"]["authorization"],
                        "Bearer fictional-refreshed",
                    )
                    self.assertEqual(
                        request.call_args_list[0].kwargs["headers"]["Authorization"],
                        "Bearer fictional-token",
                    )
                    self.assertNotIn(
                        "Authorization", request.call_args.kwargs["headers"]
                    )

    def test_expired_probe_does_not_recurse_on_refresh(self) -> None:
        """A current-user check can refresh once without starting another probe."""
        refreshed = Mock(status_code=200)
        refreshed.json.return_value = {"access_token": "fictional-refreshed"}
        with (
            patch.object(requests.Session, "post", return_value=refreshed) as refresh,
            patch.object(
                requests.Session,
                "get",
                side_effect=[Mock(status_code=401), self.response],
            ) as request,
        ):
            self.assertTrue(self.session.probe_api())
        self.assertEqual(request.call_count, 2)
        refresh.assert_called_once()

    def test_unidentified_refresh_cannot_replay_anonymous_review_requests(self) -> None:
        """Unknown-to-unknown identity is never proof that a refresh kept its owner."""
        self.response.json.return_value = {"users": []}
        refreshed = Mock(status_code=200)
        refreshed.json.return_value = {"access_token": "fictional-refreshed"}
        for endpoint in ("platform/tree/persons/FICTIONAL-1", "probe"):
            with self.subTest(endpoint=endpoint):
                epoch = self.session.authorization_epoch
                with (
                    patch.object(requests.Session, "post", return_value=refreshed),
                    patch.object(
                        requests.Session,
                        "get",
                        side_effect=[Mock(status_code=401), self.response],
                    ) as request,
                ):
                    if endpoint == "probe":
                        self.assertTrue(self.session.probe_api())
                    else:
                        self.assertEqual(self.session.get(endpoint).status_code, 401)
                self.assertEqual(request.call_count, 2)
                self.assertGreater(self.session.authorization_epoch, epoch)
                self.assertIsNone(self.session.account_identity)

    def test_refresh_failure_replaces_probing_and_prior_success_status(self) -> None:
        """Failed authentication cannot leave the UI showing an old successful check."""
        self.assertTrue(self.probe())
        with (
            patch.object(requests.Session, "get", return_value=Mock(status_code=401)),
            patch.object(self.session, "refresh_access_token", return_value=False),
        ):
            self.assertFalse(self.session.probe_api())
        self.assertEqual(self.session.last_probe_http, 401)
        self.assertEqual(self.session.last_probe_detail, "Token refresh failed")
        self.assertEqual(self.session._status_state, "API_FAIL")
        self.assertFalse(self.session.connected)
        self.assertIsNone(self.session.account_identity)

    def test_history_reuses_only_same_verified_account_environment_and_tree(
        self,
    ) -> None:
        """Verified IDs survive sign-ins while anonymous journals remain separate."""
        self.assertTrue(self.probe())
        database = Mock()
        database.get_save_path.return_value = "fictional-tree-A"
        first = review_history(database, self.session)
        later = SimpleNamespace(
            logged=True, account_identity=self.session.account_identity
        )
        self.assertEqual(review_history(database, later).scope, first.scope)
        self.assertNotIn("cis.FICTIONAL", first.scope)
        for issuer, identifier, path in (
            (self.session.api_url, "cis.FICTIONAL.B", "fictional-tree-A"),
            ("https://other.example.invalid", "cis.FICTIONAL.A", "fictional-tree-A"),
            (self.session.api_url, "cis.FICTIONAL.A", "fictional-tree-B"),
        ):
            later.account_identity = core.AccountIdentity(
                issuer, identifier, "Same name"
            )
            database.get_save_path.return_value = path
            self.assertNotEqual(review_history(database, later).scope, first.scope)
        later.account_identity = None
        anonymous = review_history(database, later).scope
        another = SimpleNamespace(logged=True, account_identity=None)
        self.assertNotEqual(review_history(database, another).scope, anonymous)
        later.authorization_epoch = 1
        self.assertNotEqual(review_history(database, later).scope, anonymous)


if __name__ == "__main__":
    unittest.main()
