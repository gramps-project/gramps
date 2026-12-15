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
from gramps.gen.fs import policy, session, sync_directions, utils
from gramps.gen.lib import (
    ChildRef,
    ChildRefType,
    Event,
    EventRef,
    EventType,
    Family,
    Person,
)
from gramps.gen.types import EventHandle, PersonHandle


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
                    patch.object(requests, "post") as network,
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
                patch.object(requests, "post") as network,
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
                patch.object(requests, "post") as network,
            ):
                with self.assertRaises(ValidationError):
                    self.post(kind, transport)
                self.assertEqual(transport.post.call_count, 1)
                transport.post_url.assert_not_called()
                network.assert_not_called()

    def test_ambiguous_upload_is_not_replayed(self) -> None:
        """A server may have accepted an upload before the adapter failed."""
        self.configuration.get.return_value = True
        for kind in ("json", "binary"):
            for failure in (requests.Timeout, TypeError, OSError):
                transport = Mock()
                transport.post.side_effect = failure("fictional upload failure")
                with (
                    self.subTest(kind=kind, error=failure.__name__),
                    patch.object(requests, "post") as raw,
                ):
                    self.assertIsNone(self.post(kind, transport))
                    transport.post.assert_called_once()
                    transport.post_url.assert_not_called()
                    raw.assert_not_called()

    def test_positional_adapter_selected_before_upload(self) -> None:
        """Preserve older adapters without probing their signatures over the network."""
        self.configuration.get.return_value = True
        for kind in ("json", "binary"):
            sent = Mock(return_value="sent")

            def post(path: str, body: object, headers: dict[str, str], /) -> object:
                """Capture the positional convention used by legacy add-ons."""
                return sent(path, body, headers)

            with self.subTest(kind=kind), patch.object(requests, "post") as raw:
                self.assertEqual(self.post(kind, SimpleNamespace(post=post)), "sent")
                sent.assert_called_once()
                raw.assert_not_called()

    def test_read_refusal_is_terminal(self) -> None:
        """A disconnected tree must not be read via an alternate transport."""
        transport = Mock()
        with patch.object(requests, "get") as raw:
            transport.get_jsonurl.side_effect = ValidationError("fictional refusal")
            with self.assertRaises(ValidationError):
                sync_directions._session_get_json(
                    transport, "/platform/tree/persons/TEST-1"
                )
            transport.get_jsonurl.side_effect = None
            transport.get_jsonurl.return_value = None
            self.assertIsNone(
                sync_directions._session_get_json(
                    transport, "/platform/tree/persons/TEST-1"
                )
            )
            transport.get_json.assert_not_called()
            transport.get_url.assert_not_called()
            raw.assert_not_called()

    def test_create_and_link_do_not_repeat_ambiguous_writes(self) -> None:
        """Do not submit the same person or relationship again with a trailing slash."""
        transport = SimpleNamespace(api_url="https://example.invalid")
        for result in (None, Mock(status_code=503, text="SENTINEL-private-response")):
            with (
                self.subTest(status=getattr(result, "status_code", None)),
                patch.object(
                    sync_directions, "_session_post_json", return_value=result
                ) as post,
                patch.object(
                    sync_directions,
                    "_gramps_name_parts",
                    return_value=("Fictional", "Example"),
                ),
                patch.object(sync_directions, "_gender_uri", return_value="unknown"),
                patch.object(sync_directions, "_birth_death_facts", return_value=[]),
            ):
                self.assertIsNone(
                    sync_directions._fs_create_person_basic(
                        transport, Mock(), Person(), ""
                    )
                )
                post.assert_called_once()
                for couple in (True, False):
                    post.reset_mock()
                    if couple:
                        success, detail = sync_directions._post_couple_relationship(
                            transport, "TEST-1", "TEST-2", ""
                        )
                    else:
                        success, detail = sync_directions._post_child_and_parents(
                            transport, "TEST-3", "TEST-1", "TEST-2", ""
                        )
                    self.assertFalse(success)
                    self.assertNotIn("SENTINEL-private-response", detail)
                    post.assert_called_once()

    def test_export_parentage_follows_the_correct_family_role(self) -> None:
        """Keep each parent's type even when exporting from the mother's record."""
        family = Family()
        father, mother, child = map(PersonHandle, ("father", "mother", "child"))
        family.set_father_handle(father)
        family.set_mother_handle(mother)
        reference = ChildRef()
        reference.ref = child
        reference.set_father_relation(ChildRefType.ADOPTED)
        reference.set_mother_relation(ChildRefType.STEPCHILD)
        family.add_child_ref(reference)
        identifiers = {mother: "TEST-1", child: "TEST-2", father: "TEST-3"}
        with patch.object(
            sync_directions, "_session_post_json", return_value=Mock(status_code=201)
        ) as post:

            def send() -> bool:
                """Exercise the same export path for each native relation."""
                return sync_directions._post_family_child(
                    self.session, family, child, identifiers, "Reviewed"
                )[0]

            self.assertTrue(send())
            payload = post.call_args.args[2]["childAndParentsRelationships"][0]
            self.assertEqual(payload["parent1"]["resourceId"], "TEST-3")
            self.assertEqual(payload["parent2"]["resourceId"], "TEST-1")
            self.assertEqual(
                payload["parent1Facts"][0]["type"], "http://gedcomx.org/AdoptiveParent"
            )
            self.assertEqual(
                payload["parent2Facts"][0]["type"], "http://gedcomx.org/StepParent"
            )
            reference.set_father_relation(ChildRefType.NONE)
            reference.set_mother_relation(ChildRefType.FOSTER)
            self.assertTrue(send())
            payload = post.call_args.args[2]["childAndParentsRelationships"][0]
            self.assertNotIn("parent1", payload)
            self.assertEqual(
                payload["parent2Facts"][0]["type"], "http://gedcomx.org/FosterParent"
            )
            reference.set_mother_relation(ChildRefType.UNKNOWN)
            self.assertTrue(send())
            payload = post.call_args.args[2]["childAndParentsRelationships"][0]
            self.assertNotIn("parent2Facts", payload)
            post.reset_mock()
            reference.set_mother_relation(ChildRefType.SPONSORED)
            self.assertFalse(send())
            reference.set_mother_relation(ChildRefType.BIRTH)
            reference.set_privacy(True)
            self.assertFalse(send())
            reference.set_privacy(False)
            identifiers[mother] = identifiers[child]
            self.assertFalse(send())
            post.assert_not_called()

    def test_export_never_relabels_or_discloses_private_vital_events(self) -> None:
        """Only the public, explicit event can establish a birth or death."""
        database = Mock()
        person = Person()
        event = Event()
        event.set_type(EventType.BAPTISM)
        reference = EventRef()
        reference.ref = EventHandle("fixture")
        person.set_birth_ref(reference)
        database.get_event_from_handle.return_value = event
        with patch.object(utils, "gramps_date_to_formal", return_value="+1900"):
            self.assertFalse(sync_directions._birth_death_facts(database, person))
            event.set_type(EventType.BIRTH)
            self.assertEqual(
                sync_directions._birth_death_facts(database, person)[0]["type"],
                "http://gedcomx.org/Birth",
            )
            event.set_privacy(True)
            self.assertFalse(sync_directions._birth_death_facts(database, person))
            event.set_privacy(False)
            reference.set_privacy(True)
            self.assertFalse(sync_directions._birth_death_facts(database, person))

    def test_created_person_identifier_must_be_unambiguous(self) -> None:
        """Do not link a local person to an error location or conflicting identity."""
        response = Mock(status_code=201)
        response.headers = {"Location": "/platform/tree/persons/TEST-1"}
        response.json.return_value = {}
        self.assertEqual(sync_directions._extract_created_person_id(response), "TEST-1")
        response.headers["X-Entity-Id"] = "TEST-2"
        self.assertFalse(sync_directions._extract_created_person_id(response))
        for location in (
            "/platform/errors/wrong",
            "https://example.invalid/platform/tree/persons/TEST-1",
            "//example.invalid/platform/tree/persons/TEST-1",
            "/platform/errors/persons/TEST-1",
            "/platform/tree/persons/TEST-1?extra=1",
        ):
            response.headers = {"Location": location}
            self.assertFalse(sync_directions._extract_created_person_id(response))
        response.headers = {}
        invalid: tuple[list[object], ...] = (
            [{"id": "TEST-1"}, {"id": "TEST-2"}],
            [{}],
            [None],
            [{"id": "bad/id"}],
        )
        for people in invalid:
            response.json.return_value = {"persons": people}
            self.assertFalse(sync_directions._extract_created_person_id(response))

    def test_source_confirmation_requires_one_consistent_identity(self) -> None:
        """Reject a conflicting or unrelated source even with a successful status."""
        response = Mock(status_code=201)
        response.headers = {
            "Location": "https://fixture.invalid/platform/sources/descriptions/S-1",
            "X-Entity-Id": "S-1",
        }
        provider = SimpleNamespace(api_url="https://fixture.invalid")
        with patch.object(sync_directions, "_session_post_json", return_value=response):
            for identifiers, expected in (
                (["S-1"], "S-1"),
                (["S-2"], None),
                (["S-1", "S-2"], None),
            ):
                response.json.return_value = {
                    "sourceDescriptions": [{"id": value} for value in identifiers]
                }
                self.assertEqual(
                    sync_directions._create_source_description(
                        provider, "Title", "Citation", "", "Review"
                    ),
                    expected,
                )
            response.headers = {"Location": "/error/S-2"}
            response.json.return_value = {}
            self.assertIsNone(
                sync_directions._create_source_description(
                    provider, "Title", "Citation", "", "Review"
                )
            )

    def test_legacy_routes_do_not_downgrade_or_redirect(self) -> None:
        """An invalid middleware endpoint must not fall through to a direct API."""
        self.configuration.get.return_value = True
        transport = SimpleNamespace(
            api_url="https://example.invalid",
            foundation_base_url="http://example.invalid",
            _using_foundation_middleware=lambda: True,
            foundation_session_token="fictional",
        )
        with patch.object(requests, "post") as raw:
            for kind in ("json", "binary"):
                with self.subTest(kind=kind), self.assertRaises(ValidationError):
                    self.post(kind, transport)
            raw.assert_not_called()
            transport.foundation_base_url = "https://middleware.example.invalid"
            self.post("binary", transport)
            self.assertFalse(raw.call_args.kwargs["allow_redirects"])
            self.assertTrue(
                raw.call_args.args[0].startswith(
                    transport.foundation_base_url + "/v1/fs/proxy/"
                )
            )

    def test_explicit_on_retains_native_wrapper_and_legacy_transport(self) -> None:
        """Enabling policy preserves both supported upload contracts."""
        self.configuration.get.return_value = True
        for kind in ("json", "binary"):
            transport = Mock()
            transport.post.return_value = "wrapper-response"
            self.assertEqual(self.post(kind, transport), "wrapper-response")
            with patch.object(requests, "post", return_value="raw-response") as network:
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
