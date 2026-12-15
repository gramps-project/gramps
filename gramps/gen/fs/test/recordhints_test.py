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
"""Check FamilySearch record hints with detached synthetic requests only."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import json
import os
from threading import Event
from typing import Any
import unittest
from unittest.mock import MagicMock, Mock, patch

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.errors import ValidationError
from gramps.gen.fs import recordhints
from gramps.gen.fs.recordhints import (
    HistoricalHintRequest,
    TreeMatchRequest,
    pending_hints,
    possible_duplicates,
)
from gramps.gen.fs.session import AccountIdentity, Session
from gramps.gen.fs.utils.linking import resolved_head
from gramps.gen.types import PersonHandle


def match(status: str = "Pending") -> dict[str, Any]:
    """Supply fictional data alongside fields the desktop must discard."""
    return {
        "id": "https://familysearch.org/ark:/61903/1:1:ZZZZ-XYZ",
        "score": 1.8,
        "confidence": 4,
        "title": "Fictional collection",
        "links": {
            "person": {
                "href": "https://apibeta.familysearch.org/platform/tree/persons/ZZZ-ZZZ"
            }
        },
        "matchInfo": [
            {
                "collection": "https://familysearch.org/platform/collections/records",
                "status": "http://familysearch.org/v1/" + status,
            }
        ],
        "content": {"gedcomx": {"persons": [{"name": "Not for local display"}]}},
    }


def duplicate(identifier: str = "ZZZZ-ABC") -> dict[str, Any]:
    """Use a fictional Atom tree entry with relatives, not a historical record."""
    person = {
        "id": identifier,
        "identifiers": {
            "http://gedcomx.org/Persistent": [
                f"https://familysearch.org/ark:/61903/4:1:{identifier}"
            ]
        },
        "names": [{"nameForms": [{"fullText": "Robin Fictional"}]}],
        "display": {"name": "Abbreviated", "birthDate": "1801", "deathDate": "1871"},
        "facts": [
            {
                "type": "http://gedcomx.org/Birth",
                "place": {"original": "Example Village"},
            }
        ],
    }
    return {
        "id": identifier,
        "confidence": 4,
        "links": {
            "person": {
                "href": f"https://apibeta.familysearch.org/platform/tree/persons/{identifier}?flag=fsh"
            }
        },
        "content": {
            "gedcomx": {
                "persons": [
                    {
                        "id": "OTHER-PID",
                        "living": True,
                        "display": {"name": "Never show me"},
                    },
                    person,
                ]
            }
        },
    }


def response(body: dict[str, Any], status: int = 200) -> MagicMock:
    """Create a single bounded HTTP response without opening any network socket."""
    reply = MagicMock(status=status)
    reply.__enter__.return_value = reply
    reply.getheader.return_value = "identity"
    reply.read1.side_effect = [json.dumps(body).encode(), b""]
    return reply


# -------------------------------------------------------------------------
# HistoricalHintTest
# -------------------------------------------------------------------------
class HistoricalHintTest(unittest.TestCase):
    """Validate scope, metadata and contextual handoff without a live sign-in."""

    def setUp(self) -> None:
        """Use fake credentials and explicit, isolated application opt-in."""
        self.database = Mock()
        self.handle = PersonHandle("fictional-local")
        self.session = Mock(spec=Session)
        self.session.api_url = "https://apibeta.familysearch.org/"
        self.session.web_url = "https://beta.familysearch.org/"
        self.session.logged = self.session.connected = self.session.verify = True
        self.session.app_key = "fictional-only"
        self.session.account_identity = AccountIdentity("beta", "fictional", "")
        self.session.authentication_current.return_value = True
        self.session._using_foundation_middleware.return_value = False
        self.session.access_token = "fictional-access"
        self.session._ensure_api_headers.side_effect = (
            lambda options: Session._ensure_api_headers(self.session, options)
        )
        for fixture in (
            patch.dict(os.environ, GRAMPS_FS_RECORD_HINTS="beta"),
            patch.object(config, "get", return_value=True),
            patch.object(recordhints, "get_fsftid", return_value="ZZZ-ZZZ"),
            patch.object(recordhints, "require_review_open"),
            patch.object(recordhints, "require_tree_connection"),
        ):
            fixture.start()
            self.addCleanup(fixture.stop)

    def prepare(self) -> HistoricalHintRequest:
        """Capture the mock profile link in the approved beta configuration."""
        return HistoricalHintRequest.prepare(
            self.database, self.handle, "ZZZ-ZZZ", self.session, 8
        )

    def test_forwarded_identifiers_require_a_confirmed_destination(self) -> None:
        """Cycles, unsafe values and incomplete chains retain the old link."""

        def forward(identifier: str) -> Mock:
            """Represent a provider resource merge."""
            return Mock(status_code=301, headers={"X-Entity-Forwarded-Id": identifier})

        for chain in (
            [forward("SECOND"), forward("FIRST")],
            [forward("SECOND"), Mock(status_code=404)],
            [forward("SECOND"), TimeoutError()],
            [forward("../unexpected")],
            [forward(str(index)) for index in range(9)],
        ):
            session = Mock()
            session.head_url.side_effect = chain
            self.assertEqual(resolved_head(session, "FIRST")[0], "FIRST")
            self.assertEqual(session.head_url.call_count, len(chain))
        session = Mock()
        session.head_url.side_effect = [
            forward("SECOND"),
            forward("THIRD"),
            Mock(status_code=200),
        ]
        self.assertEqual(resolved_head(session, "FIRST")[0], "THIRD")
        session.api_url = "https://apibeta.familysearch.org/"
        for host, expected in (
            ("evil.invalid", "FIRST"),
            ("apibeta.familysearch.org", "SECOND"),
        ):
            session.head_url.side_effect = [
                Mock(
                    status_code=301,
                    headers={
                        "Location": f"https://{host}/platform/sources/descriptions/SECOND"
                    },
                ),
                Mock(status_code=204),
            ]
            self.assertEqual(resolved_head(session, "FIRST", "source")[0], expected)

    def test_disabled_mismatched_and_expired_contexts(self) -> None:
        """An ordinary login cannot switch on hinting or override disconnection."""
        for environment in ("", "prod", "true"):
            with (
                patch.dict(os.environ, GRAMPS_FS_RECORD_HINTS=environment),
                self.assertRaises(ValidationError),
            ):
                self.prepare()
        with (
            patch.object(
                recordhints, "require_tree_connection", side_effect=ValidationError()
            ),
            self.assertRaises(ValidationError),
        ):
            self.prepare()
        with (
            patch.object(recordhints, "get_fsftid", return_value="OTHER-PID"),
            self.assertRaises(ValidationError),
        ):
            self.prepare()
        self.session.authentication_current.return_value = False
        with self.assertRaises(ValidationError):
            self.prepare()
        self.session._ensure_api_headers.assert_not_called()

    def test_pending_only_in_verified_tree(self) -> None:
        """Use the approved API paths, never retain the record or untrusted URL."""
        tree = {"trees": [{"id": "ZZZZ-ZZZZ"}]}
        entry = match()
        entry["links"]["source-linker"] = {"href": "https://evil.invalid"}
        data = {"entries": [entry, match("Accepted"), match("Rejected")]}
        request = self.prepare()
        self.assertNotIn("fictional-access", repr(request))
        with patch.object(recordhints, "build_opener") as builder:
            transport = builder.return_value.open
            transport.side_effect = [response(tree), response(data), response(tree)]
            hints = request.fetch(Event())
        self.assertEqual(len(hints), 1)
        self.assertEqual(hints[0].score, 1.8)
        self.assertEqual(hints[0].confidence, 4)
        self.assertNotIn("Not for local display", str(vars(hints[0])))
        self.assertEqual(
            hints[0].review_url,
            "https://beta.familysearch.org/tree-page-links/trees/ZZZZ-ZZZZ/persons/ZZZ-ZZZ/records/ZZZZ-XYZ?view=sourceLinker",
        )
        calls = [call.args[0] for call in transport.call_args_list]
        self.assertEqual(
            calls[0].full_url, "https://apibeta.familysearch.org/platform/trees/current"
        )
        self.assertTrue(
            calls[1].full_url.endswith(
                "/platform/tree/persons/ZZZ-ZZZ/matches?collection=records&count=20"
            )
        )
        self.assertEqual(
            calls[1].get_header("Accept"), "application/x-gedcomx-atom+json"
        )
        for sent in calls:
            self.assertNotIn("Authorization", sent.headers)
            self.assertIn("Authorization", sent.unredirected_hdrs)
            self.assertEqual(sent.get_method(), "GET")

    def test_invalid_scope_and_ranking(self) -> None:
        """Fail closed for malformed metadata, foreign links and ambiguous status."""
        for entry in (
            dict(match(), score=float("nan")),
            dict(match(), confidence=True),
            dict(match(), id="https://evil.invalid/ark:/61903/1:1:ZZZZ-XYZ"),
            dict(
                match(),
                links={
                    "person": {
                        "href": "https://api.familysearch.org/platform/tree/persons/OTHER-ID"
                    }
                },
            ),
            match("Unknown"),
        ):
            with self.assertRaises(ValidationError):
                pending_hints({"entries": [entry]}, "beta", "ZZZZ-ZZZZ", "ZZZ-ZZZ")

    def test_empty_is_different_from_unavailable(self) -> None:
        """Only a successful empty match response represents no matches."""
        tree = {"trees": [{"id": "ZZZZ-ZZZZ"}]}
        with patch.object(recordhints, "build_opener") as builder:
            transport = builder.return_value.open
            transport.side_effect = [response(tree), response({}, 204)]
            self.assertEqual(self.prepare().fetch(Event()), ())
            for status in (301, 302, 401, 403, 404, 410, 429, 500):
                transport.side_effect = [response(tree), response({}, status)]
                with self.subTest(status=status), self.assertRaises(ValidationError):
                    self.prepare().fetch(Event())
            transport.side_effect = [
                response(tree),
                response({"entries": [match()]}),
                response({"trees": [{"id": "OTHER-TREE"}]}),
            ]
            with self.assertRaises(ValidationError):
                self.prepare().fetch(Event())

    def test_middleware_remains_scoped(self) -> None:
        """Use only the configured HTTPS proxy with its own session token."""
        self.session._using_foundation_middleware.return_value = True
        self.session.foundation_base_url = "https://fictional.invalid/api"
        self.session.foundation_session_token = "fictional-proxy"
        self.session.foundation_access_code = "fictional-code"
        request = self.prepare()
        self.assertEqual(request.root, "https://fictional.invalid/api/v1/fs/proxy/")
        self.assertEqual(request.headers["authorization"], "Bearer fictional-proxy")
        self.session.foundation_base_url = "http://localhost:1234"
        with self.assertRaises(ValidationError):
            self.prepare()

    def test_tree_matches_need_separate_approval(self) -> None:
        """Never treat access to records as permission to search tree profiles."""
        for value in ("", "true", "prod"):
            with (
                patch.dict(os.environ, GRAMPS_FS_TREE_MATCHES=value),
                self.assertRaises(ValidationError),
            ):
                TreeMatchRequest.prepare(
                    self.database, self.handle, "ZZZ-ZZZ", self.session, 8
                )
        self.session._ensure_api_headers.assert_not_called()
        with patch.dict(
            os.environ, GRAMPS_FS_RECORD_HINTS="", GRAMPS_FS_TREE_MATCHES="beta"
        ):
            with self.assertRaises(ValidationError):
                self.prepare()
            request = TreeMatchRequest.prepare(
                self.database, self.handle, "ZZZ-ZZZ", self.session, 8
            )
        tree = {"trees": [{"id": "GLOBAL"}]}
        first = duplicate()
        first["matchInfo"] = [
            {"collection": "https://familysearch.org/platform/collections/tree"}
        ]
        second = duplicate("ZZZZ-XYZ")
        second["content"]["gedcomx"]["persons"][1]["display"].pop("deathDate")
        result = {
            "entries": [first, second],
            "links": {
                "person": {
                    "href": "https://apibeta.familysearch.org/platform/tree/persons/ZZZ-ZZZ?flag=fsh"
                }
            },
        }
        with patch.object(recordhints, "build_opener") as builder:
            transport = builder.return_value.open
            transport.side_effect = [response(tree), response(result), response(tree)]
            (candidate,) = request.fetch(Event())
            sent = transport.call_args_list[1].args[0]
            self.assertEqual(
                sent.full_url,
                "https://apibeta.familysearch.org/platform/tree/persons/ZZZ-ZZZ/matches?collection=tree&status=pending&count=20",
            )
            self.assertEqual(sent.get_method(), "GET")
            self.assertIsNone(sent.data)
            self.assertNotIn("Authorization", sent.headers)
            self.assertIn("Authorization", sent.unredirected_hdrs)
            self.assertEqual(candidate.record.names, ("Robin Fictional",))
            self.assertEqual(candidate.record.identifier, "ZZZZ-ABC")
            self.assertEqual(candidate.confidence, 4)
            self.assertEqual(
                [fact.value for fact in candidate.record.facts],
                ["1801", "Example Village", "1871"],
            )
            self.assertNotIn("Never show me", str(candidate.record))
            self.assertNotIn("Robin", repr(candidate))
            transport.side_effect = [
                response(tree),
                response(result),
                response({"trees": [{"id": "OTHER-ID"}]}),
            ]
            with self.assertRaises(ValidationError):
                request.fetch(Event())
            cancelled = Event()
            cancelled.set()
            transport.reset_mock()
            with self.assertRaises(ValidationError):
                request.fetch(cancelled)
            transport.assert_not_called()

    def test_tree_matches_are_not_identity_decisions(self) -> None:
        """Omit restricted or uncertain people and already decided matches."""
        for changes in (
            {"living": True},
            {"private": True},
            {"restricted": True},
            {"living": 0},
            {"display": {"birthDate": "1801"}},
            {"display": {"deathDate": "2999"}},
        ):
            entry = duplicate()
            entry["content"]["gedcomx"]["persons"][1].update(changes)
            self.assertEqual(
                possible_duplicates({"entries": [entry]}, "beta", "GLOBAL", "ZZZ-ZZZ"),
                (),
            )
        for field in ("facts", "names"):
            entry = duplicate()
            entry["content"]["gedcomx"]["persons"][1][field][0]["private"] = True
            self.assertEqual(
                possible_duplicates({"entries": [entry]}, "beta", "GLOBAL", "ZZZ-ZZZ"),
                (),
            )
        for status in ("Accepted", "Rejected"):
            entry = duplicate()
            entry["matchInfo"] = [
                {
                    "collection": "https://familysearch.org/platform/collections/tree",
                    "status": "http://familysearch.org/v1/" + status,
                }
            ]
            self.assertEqual(
                possible_duplicates({"entries": [entry]}, "beta", "GLOBAL", "ZZZ-ZZZ"),
                (),
            )

    def test_refuse_ambiguous_tree_matches(self) -> None:
        """Do not conflate environments, subjects, record feeds or repeated IDs."""
        mixed = duplicate()
        mixed["content"]["gedcomx"]["persons"][1]["id"] = "OTHER-ID"
        for entries in (
            [duplicate("ZZZ-ZZZ")],
            [duplicate(), duplicate()],
            [mixed],
            [match()],
            [dict(duplicate(), links={})],
            [dict(duplicate(), confidence=False)],
            [dict(duplicate(), matchInfo=match()["matchInfo"])],
            [
                dict(
                    duplicate(),
                    links={
                        "person": {
                            "href": "https://api.familysearch.org/platform/tree/persons/ZZZZ-ABC"
                        }
                    },
                )
            ],
        ):
            with self.assertRaises(ValidationError):
                possible_duplicates({"entries": entries}, "beta", "GLOBAL", "ZZZ-ZZZ")
