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

"""Reject native provider writes before any real transport is reached."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch
import requests

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.errors import ValidationError
from gramps.gen.fs import policy, session, sync_directions


# -------------------------------------------------------------------------
# WebsiteWritePolicyTest
# -------------------------------------------------------------------------
class WebsiteWritePolicyTest(unittest.TestCase):
    """Use fictional transports while covering wrapper, retry and raw paths."""

    def setUp(self) -> None:
        """Replace only the policy configuration and never create a live login."""
        config_patch = patch.object(policy, "config")
        self.configuration = config_patch.start()
        self.addCleanup(config_patch.stop)
        self.configuration.get.return_value = False
        self.session = session.Session.__new__(session.Session)
        requests.Session.__init__(self.session)
        self.session.auth_provider = "direct"
        self.session.foundation_base_url = "https://middleware.example.invalid"

    def post(self, kind: str, transport: Any) -> Any:
        """Call one existing native upload wrapper with fictional content."""
        if kind == "json":
            return sync_directions._session_post_json(
                transport, "/platform/tree/persons", {}
            )
        return sync_directions._session_post_binary(
            transport, "/platform/memories/memories", b"fictional", {}
        )

    def test_off_rejects_every_native_mutation_before_routing(self) -> None:
        """POST, PUT, PATCH and DELETE do not reach requests while disabled."""
        for method in ("post", "put", "patch", "delete"):
            with (
                self.subTest(method=method),
                patch.object(requests.Session, method) as network,
            ):
                with self.assertRaises(ValidationError):
                    getattr(self.session, method)(
                        "https://api.familysearch.org/platform/tree/persons"
                    )
                network.assert_not_called()

    def test_send_rechecks_policy_for_direct_and_proxy_writes(self) -> None:
        """Prepared or redirected API writes cannot bypass the dispatch check."""
        for url in (
            "https://api.familysearch.org/platform/tree/persons",
            "https://middleware.example.invalid/v1/fs/proxy/platform/tree/persons",
            "https://middleware.example.invalid/prefix/v1/fs/proxy-abs?url=https://example.invalid",
        ):
            request = requests.Request("POST", url).prepare()
            with (
                self.subTest(url=url),
                patch.object(requests.Session, "send") as network,
            ):
                with self.assertRaises(ValidationError):
                    self.session.send(request)
                network.assert_not_called()

    def test_read_and_authentication_transports_remain_available(self) -> None:
        """The website policy does not block reads, login, refresh or logout."""
        for method, url in (
            ("GET", "https://api.familysearch.org/platform/tree/persons"),
            ("HEAD", "https://api.familysearch.org/platform/tree/persons"),
            ("POST", "https://ident.familysearch.org/cis-web/oauth2/v3/token"),
            ("POST", "https://middleware.example.invalid/v1/fs/login/start"),
            ("POST", "https://middleware.example.invalid/v1/fs/token/refresh"),
            ("POST", "https://middleware.example.invalid/v1/fs/logout"),
        ):
            request = requests.Request(method, url).prepare()
            with (
                self.subTest(url=url),
                patch.object(
                    requests.Session, "send", return_value="fictional-response"
                ) as network,
            ):
                self.assertEqual(self.session.send(request), "fictional-response")
                network.assert_called_once()

    def test_off_rejects_wrappers_and_raw_fallbacks(self) -> None:
        """JSON and media uploads are blocked even with an external session wrapper."""
        for kind in ("json", "binary"):
            for transport in (Mock(), SimpleNamespace()):
                with (
                    self.subTest(kind=kind),
                    patch.object(sync_directions.requests, "post") as network,
                ):
                    with self.assertRaises(ValidationError):
                        self.post(kind, transport)
                    network.assert_not_called()
                    if isinstance(transport, Mock):
                        transport.post.assert_not_called()

    def test_policy_denial_never_activates_a_compatibility_fallback(self) -> None:
        """An adapter denial must propagate rather than trying a second transport."""
        self.configuration.get.return_value = True
        for kind in ("json", "binary"):
            transport = Mock()
            transport.post.side_effect = ValidationError("Fictional policy rejection")
            with (
                self.subTest(kind=kind),
                patch.object(sync_directions.requests, "post") as network,
            ):
                with self.assertRaises(ValidationError):
                    self.post(kind, transport)
                network.assert_not_called()
                transport.post_url.assert_not_called()

    def test_setting_change_during_wrapper_failure_prevents_fallback(self) -> None:
        """Disabling writes after one failure prevents alternate uploads."""

        def disable(*args: Any, **kwargs: Any) -> None:
            """Simulate an adapter failure after a user disables website writes."""
            self.configuration.get.return_value = False
            raise TypeError("Fictional wrapper failure")

        for kind in ("json", "binary"):
            self.configuration.get.return_value = True
            transport = Mock()
            transport.post.side_effect = disable
            with (
                self.subTest(kind=kind),
                patch.object(sync_directions.requests, "post") as network,
            ):
                with self.assertRaises(ValidationError):
                    self.post(kind, transport)
                self.assertEqual(transport.post.call_count, 1)
                transport.post_url.assert_not_called()
                network.assert_not_called()

    def test_explicit_on_retains_native_wrapper_and_legacy_transport(self) -> None:
        """Enabling policy preserves both supported upload contracts."""
        self.configuration.get.return_value = True
        for kind in ("json", "binary"):
            transport = Mock()
            transport.post.return_value = "wrapper-response"
            self.assertEqual(self.post(kind, transport), "wrapper-response")
            with patch.object(
                sync_directions.requests, "post", return_value="raw-response"
            ) as network:
                self.assertEqual(
                    self.post(
                        kind,
                        SimpleNamespace(
                            api_url="https://example.invalid", access_token=""
                        ),
                    ),
                    "raw-response",
                )
                network.assert_called_once()
