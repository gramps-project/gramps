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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Regression checks for account/tree isolation without provider requests."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.fs import actions, lifecycle, tags, tree
from gramps.gen.fs.fs_import import deserializer, events, places
from gramps.gen.errors import ValidationError
from gramps.gen.fs.person.mixins.cache import CacheMixin
from gramps.gen.fs.utils.index import FS_INDEX_PEOPLE, FS_INDEX_PLACES
from gramps.gen.fs.utils.linking import link_gramps_fs_id
from gramps.gen.fs.session import Session
from gramps.gen.db import DbTxn
from gramps.gen.db.utils import make_database
from gramps.gen.dbstate import DbState
from gramps.gen.lib import Event, EventRef, EventType, Person


# -------------------------------------------------------------------------
# ProviderLifecycleTest
# -------------------------------------------------------------------------
class ProviderLifecycleTest(unittest.TestCase):
    """Use actual deserialisation and synthetic HTTP payloads."""

    def setUp(self) -> None:
        """Start a distinct authorisation context for each check."""
        self.session = Mock(authorization_epoch=1)
        self.session.head_url.return_value = None
        self.patch = patch.object(tree, "_fs_session", self.session)
        self.patch.start()
        lifecycle.bind_context(self.session)
        self.provider_tree = tree.Tree()
        self.mixin = CacheMixin()
        self.tree_patch = patch.object(CacheMixin, "fs_Tree", self.provider_tree)
        self.tree_patch.start()

    def tearDown(self) -> None:
        """Discard all fictional provider state and restore class/global objects."""
        lifecycle.invalidate()
        self.tree_patch.stop()
        self.patch.stop()

    def respond(self, person: dict[str, object]) -> None:
        """Make the fake session supply one authorised profile payload."""
        response = Mock(status_code=200)
        response.headers = {}
        response.json.return_value = {"persons": [person]}
        self.session.get_url.return_value = response

    def test_link_respects_empty_caller_transaction_and_rollback(self) -> None:
        """Never independently commit a caller's first change or cache an abort."""
        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        person = Person()
        with DbTxn("Fixture", database) as transaction:
            database.add_person(person, transaction)
        link_gramps_fs_id(database, person, "TEST-1")
        self.assertEqual(FS_INDEX_PEOPLE["TEST-1"], person.handle)
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with DbTxn("Caller", database) as caller:
                link_gramps_fs_id(database, person, "TEST-2")
                self.assertIs(database.transaction, caller)
                self.assertNotIn("TEST-2", FS_INDEX_PEOPLE)
                raise RuntimeError("cancel")
        self.assertEqual(person.get_attribute_list()[0].get_value(), "TEST-1")
        stored = database.get_person_from_handle(person.handle)
        self.assertEqual(stored.get_attribute_list()[0].get_value(), "TEST-1")
        with DbTxn("Caller", database):
            link_gramps_fs_id(database, person, "TEST-3")
        self.assertNotIn("TEST-1", FS_INDEX_PEOPLE)
        self.assertEqual(FS_INDEX_PEOPLE["TEST-3"], person.handle)
        with DbTxn("Account changed", database):
            link_gramps_fs_id(database, person, "TEST-4")
            lifecycle.invalidate()
        self.assertFalse(FS_INDEX_PEOPLE)

    def test_epoch_clears_indexes_trees_and_aliases(self) -> None:
        """Account changes erase objects and native IDs without rebinding dictionaries."""
        aliases = (deserializer.Person.index, FS_INDEX_PEOPLE, FS_INDEX_PLACES)
        self.respond({"id": "TEST-1"})
        self.mixin._ensure_person_cached("TEST-1", with_relatives=False)
        FS_INDEX_PEOPLE["TEST-1"] = "local-person"
        FS_INDEX_PLACES["place"] = "local-place"
        self.session.authorization_epoch += 1
        lifecycle.bind_context(self.session)
        self.assertFalse(self.provider_tree._persons)
        self.assertTrue(all(not mapping for mapping in aliases))
        self.assertIs(deserializer.Person.index, deserializer.Person._index)

    def test_unnumbered_fact_never_matches_an_unrelated_event(self) -> None:
        """Compare event values when a provider and a local event lack IDs."""
        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        person = Person()
        fact = SimpleNamespace(
            id="",
            type="http://gedcomx.org/Death",
            date=None,
            place=None,
            value="",
            notes=[],
        )
        with DbTxn("Fictional events", database) as transaction:
            birth = Event()
            birth.set_type(EventType.BIRTH)
            database.add_event(birth, transaction)
            reference = EventRef()
            reference.ref = birth.handle
            person.add_event_ref(reference)
            death = events.add_event(database, transaction, fact, person)
            self.assertNotEqual(death.handle, birth.handle)
            self.assertEqual(death.get_type(), EventType.DEATH)
            reference = EventRef()
            reference.ref = death.handle
            person.add_event_ref(reference)
            self.assertEqual(
                events.add_event(database, transaction, fact, person).handle,
                death.handle,
            )

    def test_place_cycle_stops_before_creating_any_records(self) -> None:
        """A self-referencing provider jurisdiction cannot recurse or mutate the tree."""
        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        incoming = SimpleNamespace(
            id="17", jurisdiction=SimpleNamespace(resourceId="17")
        )
        self.session.get_url.return_value = Mock(status_code=200)
        self.session.get_url.return_value.json.return_value = {"places": [{"id": "17"}]}
        with (
            patch.dict(deserializer.PlaceDescription._index, {"17": incoming}),
            patch.object(deserializer, "deserialize_json"),
            self.assertRaises(ValidationError),
            DbTxn("Fictional cycle", database) as transaction,
        ):
            places.add_place(database, transaction, incoming)
        self.session.get_url.assert_called_once()
        self.assertFalse(list(database.get_place_handles()))

    def test_sync_tags_rollback_with_empty_caller_transaction(self) -> None:
        """Creating the first sync tag must not create a second transaction."""
        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        person = Person()
        with DbTxn("Fixture", database) as transaction:
            database.add_person(person, transaction)
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with DbTxn("Caller", database) as caller:
                tags.set_sync_status_for_person(database, person, is_synced=True)
                self.assertIs(database.transaction, caller)
                raise RuntimeError("cancel")
        self.assertFalse(database.get_tag_from_name(tags.TAG_SYNCED))
        self.assertFalse(person.get_tag_list())
        self.assertFalse(database.get_person_from_handle(person.handle).get_tag_list())

    def test_changed_local_link_discards_stale_cached_person(self) -> None:
        """A valid local handle is not proof that the remote identifier still matches."""
        database = make_database("sqlite")
        database.load(":memory:")
        self.addCleanup(database.close)
        original, current = Person(), Person()
        with DbTxn("Fixture", database) as transaction:
            database.add_person(original, transaction)
            database.add_person(current, transaction)
        link_gramps_fs_id(database, current, "TEST-1")
        FS_INDEX_PEOPLE["TEST-1"] = original.handle
        found = actions._find_person_by_fsid(database, "TEST-1")
        if found is None:
            self.fail("The actual owner of the link was not found")
        self.assertEqual(found.handle, current.handle)

    def test_local_database_change_invalidates_provider_context(self) -> None:
        """Even the same account must not retain handles from another local tree."""
        lifecycle.bind_context(self.session, SimpleNamespace(is_open=lambda: False))
        FS_INDEX_PEOPLE["TEST-1"] = "other-tree-handle"
        lifecycle.bind_context(self.session, SimpleNamespace(is_open=lambda: False))
        self.assertFalse(FS_INDEX_PEOPLE)

    def test_actual_session_observes_native_database_close(self) -> None:
        """The concrete requests-based Session must subscribe, not just a helper class."""
        session = Session.__new__(Session)
        session.authorization_epoch = 1
        state = DbState()
        session.bind_context(dbstate=state)
        FS_INDEX_PEOPLE["TEST-1"] = "old-tree-handle"
        state.emit("no-database", ())
        self.assertFalse(FS_INDEX_PEOPLE)

    def test_failed_fetch_never_recovers_unscoped_global_person(self) -> None:
        """A failed authorised fetch cannot resurrect another account's cached payload."""
        old = deserializer.Person()
        old.id = "TEST-1"
        deserializer.Person.index[old.id] = old
        self.session.get_url.return_value = None
        self.provider_tree.add_persons([old.id])
        self.assertNotIn(old.id, self.provider_tree._persons)

    def test_force_refresh_removes_deleted_facts(self) -> None:
        """Refreshing replaces collections instead of merging removed facts back in."""
        self.respond(
            {
                "id": "TEST-1",
                "facts": [{"id": "old-fact", "type": "http://gedcomx.org/Birth"}],
            }
        )
        first = self.mixin._ensure_person_cached("TEST-1", with_relatives=False)
        self.assertEqual(len(first.facts), 1)
        self.respond({"id": "TEST-1", "facts": []})
        refreshed = self.mixin._ensure_person_cached(
            "TEST-1", with_relatives=False, force=True
        )
        self.assertFalse(refreshed.facts)
        self.assertIsNot(first, refreshed)

    def test_late_response_is_discarded_after_logout(self) -> None:
        """Data fetched before sign-out is never deserialised after sign-out."""
        self.respond({"id": "TEST-1"})
        response = self.session.get_url.return_value

        def sign_out(*args: object) -> object:
            """Invalidate the account while its network request is in flight."""
            lifecycle.invalidate()
            return response

        self.session.get_url.side_effect = sign_out
        self.provider_tree.add_persons(["TEST-1"])
        self.assertFalse(self.provider_tree._persons)
        self.assertFalse(deserializer.Person.index)

    def test_comparison_never_uses_legacy_disk_cache(self) -> None:
        """An unauthorised response cannot authorise account-unscoped files."""
        self.session.get_url.return_value = None
        old_cache = Mock()
        with patch.object(CacheMixin, "_cache", old_cache):
            person = self.mixin._ensure_person_cached("TEST-1", with_relatives=False)
        old_cache.read_json.assert_not_called()
        old_cache.write_json.assert_not_called()
        self.assertFalse(person.id)

    def test_account_changes_during_json_decode_are_discarded(self) -> None:
        """Single-profile loading checks context after response decoding as well."""
        self.respond({"id": "TEST-1"})

        def decode() -> dict[str, object]:
            """Simulate asynchronous sign-out just before deserialisation."""
            lifecycle.invalidate()
            return {"persons": [{"id": "TEST-1"}]}

        self.session.get_url.return_value.json.side_effect = decode
        self.provider_tree.add_person("TEST-1")
        self.assertFalse(self.provider_tree._persons)
        self.assertFalse(deserializer.Person.index)
