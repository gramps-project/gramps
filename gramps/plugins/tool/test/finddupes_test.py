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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Exercise cancellable duplicate search using fictional person records."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import Person
from gramps.gui.managedwindow import ManagedWindow
from gramps.plugins.tool import finddupes


class FakeSurname:
    """Supply one fictional surname to Gramps' matching key builder."""

    def __init__(self, value: str) -> None:
        self.value = value

    def get_surname(self) -> str:
        return self.value


class FakeName:
    """Provide the surname interface consumed by duplicate search."""

    def __init__(self, surname: str) -> None:
        self.surname = surname

    def get_surname_list(self) -> list[FakeSurname]:
        return [FakeSurname(self.surname)]


class FakePerson:
    """Represent a fictional person without creating a persistent record."""

    def __init__(self, handle: str, surname: str, gender: int) -> None:
        self.handle = handle
        self.name = FakeName(surname)
        self.gender = gender

    def get_primary_name(self) -> FakeName:
        return self.name

    def get_gender(self) -> int:
        return self.gender


class FakeDb:
    """Expose the small read-only database surface used by the search."""

    def __init__(self, people: list[FakePerson]) -> None:
        self.people = {person.handle: person for person in people}
        self.handlers: dict[int, tuple[str, object]] = {}
        self.next_handler = 1

    def iter_person_handles(self):
        return iter(self.people)

    def get_person_from_handle(self, handle: str) -> FakePerson:
        return self.people[handle]

    def get_number_of_people(self) -> int:
        return len(self.people)

    def connect(self, signal: str, callback) -> int:
        signal_id = self.next_handler
        self.next_handler += 1
        self.handlers[signal_id] = (signal, callback)
        return signal_id

    def disconnect(self, signal_id: int) -> None:
        self.handlers.pop(signal_id)


class FakeDbState:
    """Keep the active fictional tree identity for lifecycle checks."""

    def __init__(self, db: FakeDb) -> None:
        self.db = db
        self.handlers: dict[int, tuple[str, object]] = {}
        self.next_handler = 1

    def is_open(self) -> bool:
        return self.db is not None

    def connect(self, signal: str, callback) -> int:
        signal_id = self.next_handler
        self.next_handler += 1
        self.handlers[signal_id] = (signal, callback)
        return signal_id

    def disconnect(self, signal_id: int) -> None:
        self.handlers.pop(signal_id)


class FakeProgress:
    """Track progress and optionally trigger cancellation or window closure."""

    def __init__(self, on_step=None) -> None:
        self.cancelled = False
        self.steps = 0
        self.closed = False
        self.on_step = on_step
        self.passes: list[tuple[str, int]] = []

    def set_pass(self, label: str, total: int) -> None:
        self.passes.append((label, total))

    def step(self) -> None:
        self.steps += 1
        if self.on_step:
            self.on_step(self)

    def get_cancelled(self) -> bool:
        return self.cancelled

    def close(self) -> None:
        self.closed = True


class FakeControl:
    """Record sensitivity changes for the search controls."""

    def __init__(self) -> None:
        self.sensitive = True

    def set_sensitive(self, value: bool) -> None:
        self.sensitive = value


class FakeStatus:
    """Keep the user-visible search status without constructing a window."""

    def set_text(self, value: str) -> None:
        self.text = value


class DuplicateSearchLifecycleTest(unittest.TestCase):
    """Verify completed-result publication and incomplete-run cleanup."""

    def make_tool(self, people: list[FakePerson]):
        db = FakeDb(people)
        dbstate = FakeDbState(db)
        instance = finddupes.DuplicatePeopleTool.__new__(finddupes.DuplicatePeopleTool)
        instance.db = db
        instance.dbstate = dbstate
        instance.map = {}
        instance.list = []
        instance.length = 0
        instance.use_soundex = 0
        instance._search_generation = 0
        instance._search_run = None
        instance._search_active = False
        instance._search_source = 0
        instance._search_in_callback = False
        instance._search_revision = 0
        instance._search_db_handlers = []
        instance._search_dbstate_handlers = []
        instance._search_closed = False
        instance.search_controls = [FakeControl(), FakeControl()]
        instance.search_status = FakeStatus()
        instance.window = None
        instance.track = None
        instance.uistate = Mock(busy=False)
        instance.update = None
        instance.options = SimpleNamespace(
            handler=SimpleNamespace(options_dict={}, save_options=lambda: None)
        )
        instance._connect_search_signals()
        return instance, db, dbstate

    def start(self, instance, *, progress=None):
        callback = {}
        progress = progress or FakeProgress()
        idle_add = (
            lambda function, generation: callback.update(
                function=function, generation=generation
            )
            or 17
        )
        with (
            patch.object(finddupes.GLib, "idle_add", side_effect=idle_add),
            patch.object(finddupes, "ProgressMeter", return_value=progress),
        ):
            self.assertTrue(instance.find_potentials(0.5, use_soundex=0))
        return callback

    def drain(self, instance, callback):
        with (
            patch.object(finddupes, "ErrorDialog"),
            patch.object(finddupes, "OkDialog"),
            patch.object(finddupes, "RunDatabaseRepair"),
        ):
            while callback["function"](callback["generation"]):
                pass

    def reference_results(self, db, threshold, scores):
        """Mirror the pre-existing synchronous pair order and tie handling."""
        groups = {Person.MALE: {}, Person.FEMALE: {}}
        for handle, person in db.people.items():
            groups.setdefault(person.get_gender(), {}).setdefault(
                person.get_primary_name().get_surname_list()[0].get_surname(), []
            ).append(handle)
        results = {}
        for handle, person in db.people.items():
            group = groups[
                Person.MALE if person.get_gender() == Person.MALE else Person.FEMALE
            ][person.get_primary_name().get_surname_list()[0].get_surname()]
            for other in group:
                if handle == other:
                    continue
                if other in results and results[other][0] == handle:
                    continue
                chance = scores.get((handle, other), scores.get((other, handle), -1))
                if chance >= threshold:
                    current = results.get(handle)
                    if current is None or current[1] > chance:
                        results[handle] = (other, chance)
        return results

    def test_complete_search_matches_existing_pair_order(self):
        people = [
            FakePerson("P1", "Smith", Person.MALE),
            FakePerson("P2", "Smith", Person.MALE),
            FakePerson("P3", "Smith", Person.MALE),
            FakePerson("P4", "Jones", Person.FEMALE),
            FakePerson("P5", "Smith", Person.FEMALE),
        ]
        instance, db, _ = self.make_tool(people)
        scores = {
            ("P1", "P2"): 0.8,
            ("P1", "P3"): 0.6,
            ("P2", "P3"): 0.8,
            ("P4", "P5"): 0.9,
        }
        instance.compare_people = lambda first, second: scores.get(
            (first.handle, second.handle), scores.get((second.handle, first.handle), -1)
        )
        opened = []
        instance._open_match_results = lambda: opened.append(instance.map.copy())
        callback = self.start(instance)

        self.drain(instance, callback)

        expected = self.reference_results(db, 0.5, scores)
        self.assertEqual(instance.map, expected)
        self.assertEqual(instance.list, sorted(expected))
        self.assertEqual(opened, [expected])
        self.assertEqual(instance.options.handler.options_dict["soundex"], 0)

    def test_find_dialog_declares_selectable_search_status(self):
        builder = Gtk.Builder.new_from_file(
            str(Path(finddupes.__file__).with_name("finddupes.glade"))
        )

        status = builder.get_object("search_status")
        button = builder.get_object("button10")

        self.assertIsNotNone(status)
        self.assertTrue(status.get_line_wrap())
        self.assertTrue(status.get_selectable())
        self.assertEqual(button.get_label(), "_Find")

    def test_cancel_discards_all_staged_candidates_and_keeps_options(self):
        people = [
            FakePerson("P1", "Smith", Person.MALE),
            FakePerson("P2", "Smith", Person.MALE),
        ]
        instance, _, _ = self.make_tool(people)
        instance.use_soundex = 1
        instance.map = {"previous": ("state", 1)}
        instance.compare_people = lambda first, second: 1.0
        progress = FakeProgress()
        callback = self.start(instance, progress=progress)
        progress.cancelled = True

        self.drain(instance, callback)

        self.assertEqual(instance.map, {})
        self.assertEqual(instance.list, [])
        self.assertEqual(instance.use_soundex, 1)
        self.assertEqual(instance.options.handler.options_dict, {})
        self.assertIn("cancelled", instance.search_status.text.lower())
        self.assertTrue(progress.closed)

    def test_changed_tree_discards_run_before_any_comparison(self):
        people = [FakePerson("P1", "Smith", Person.MALE)]
        instance, _, dbstate = self.make_tool(people)
        callback = self.start(instance)
        dbstate.db = FakeDb([])
        compared = []
        instance.compare_people = lambda first, second: compared.append(True) or 1.0

        self.drain(instance, callback)

        self.assertEqual(compared, [])
        self.assertEqual(instance.map, {})
        self.assertEqual(instance.options.handler.options_dict, {})
        self.assertIn("stopped", instance.search_status.text.lower())

    def test_record_change_during_indexing_discards_staged_results(self):
        people = [
            FakePerson("P1", "Smith", Person.MALE),
            FakePerson("P2", "Smith", Person.MALE),
        ]
        instance, db, _ = self.make_tool(people)

        def change_record_on_progress(progress):
            progress.on_step = None
            for signal, callback in db.handlers.values():
                if signal == "person-update":
                    callback()
                    return

        progress = FakeProgress(on_step=change_record_on_progress)
        instance.compare_people = lambda first, second: 1.0
        callback = self.start(instance, progress=progress)

        self.drain(instance, callback)

        self.assertEqual(instance.map, {})
        self.assertEqual(instance.list, [])
        self.assertEqual(instance.options.handler.options_dict, {})
        self.assertIn("stopped", instance.search_status.text.lower())

    def test_cleanup_during_gtk_event_pump_stops_remaining_batch(self):
        people = [
            FakePerson("P1", "Smith", Person.MALE),
            FakePerson("P2", "Smith", Person.MALE),
        ]
        instance, _, _ = self.make_tool(people)
        callback = {}

        def close_on_step(progress):
            progress.on_step = None
            instance.clean_up()

        progress = FakeProgress(on_step=close_on_step)
        callback = self.start(instance, progress=progress)
        compared = []
        instance.compare_people = lambda first, second: compared.append(True) or 1.0

        with patch.object(ManagedWindow, "clean_up"):
            self.drain(instance, callback)

        self.assertEqual(progress.steps, 1)
        self.assertEqual(compared, [])
        self.assertEqual(instance.map, {})
        self.assertIsNone(instance._search_run)


if __name__ == "__main__":
    unittest.main()
