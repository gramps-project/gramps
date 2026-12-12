#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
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

"""Tools/Database Processing/Find Possible Duplicate People"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
#
# GNOME libraries
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.lib import Event, Person
from gramps.gui.utils import ProgressMeter
from gramps.gui.plug import tool
from gramps.gen.soundex import soundex, compare
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.display.place import displayer as place_displayer
from gramps.gui.dialog import OkDialog
from gramps.gui.dialog import ErrorDialog
from gramps.gui.listmodel import ListModel
from gramps.gen.errors import WindowActiveError, HandleError
from gramps.gen.types import PersonHandle
from gramps.gui.merge import MergePerson
from gramps.gui.display import display_help
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.dialog import RunDatabaseRepair
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gui.glade import Glade

LOG = logging.getLogger(__name__)
SEARCH_BATCH_SIZE = 64
SEARCH_TIME_BUDGET = 0.02

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
_val2label = {
    0.25: _("Low"),
    1.0: _("Medium"),
    2.0: _("High"),
}

WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Find_Possible_Duplicate_People", "manual")


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def is_initial(name):
    if len(name) > 2:
        return 0
    elif len(name) == 2:
        if name[0] == name[0].upper() and name[1] == ".":
            return 1
    else:
        return name[0] == name[0].upper()


# -------------------------------------------------------------------------
#
# The Actual tool.
#
# -------------------------------------------------------------------------
class DuplicatePeopleTool(tool.Tool, ManagedWindow):
    def __init__(self, dbstate, user, options_class, name, callback=None):
        uistate = user.uistate

        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.dbstate = dbstate
        self.uistate = uistate
        self.map = {}
        self.list = []
        self.index = 0
        self.merger = None
        self.mergee = None
        self.removed = {}
        self.update = callback
        self.use_soundex = 1
        self._search_generation = 0
        self._search_run = None
        self._search_active = False
        self._search_source = 0
        self._search_in_callback = False
        self._search_revision = 0
        self._search_db_handlers = []
        self._search_dbstate_handlers = []
        self._search_closed = False
        self._completed_search = None
        self._connect_search_signals()

        top = Glade(toplevel="finddupes", also_load=["liststore1"])

        # retrieve options
        threshold = self.options.handler.options_dict["threshold"]
        use_soundex = self.options.handler.options_dict["soundex"]

        my_menu = Gtk.ListStore(str, object)
        for val in sorted(_val2label):
            my_menu.append([_val2label[val], val])

        self.soundex_obj = top.get_object("soundex")
        self.soundex_obj.set_active(use_soundex)
        self.soundex_obj.show()

        self.menu = top.get_object("menu")
        self.menu.set_model(my_menu)
        values = sorted(_val2label)
        self.menu.set_active(values.index(threshold) if threshold in values else 0)
        self.search_status = top.get_object("search_status")
        self.search_button = top.get_object("button10")
        self.search_controls = [self.soundex_obj, self.menu, self.search_button]

        window = top.toplevel
        self.set_window(
            window, top.get_object("title"), _("Find Possible Duplicate People")
        )
        self.setup_configs("interface.duplicatepeopletool", 430, 270)

        top.connect_signals(
            {
                "on_do_merge_clicked": self.__dummy,
                "on_help_show_clicked": self.__dummy,
                "on_delete_show_event": self.__dummy,
                "on_merge_ok_clicked": self.on_merge_ok_clicked,
                "destroy_passed_object": self.close,
                "on_help_clicked": self.on_help_clicked,
                "on_delete_merge_event": self.close,
                "on_delete_event": self.close,
            }
        )

        self.show()

    def build_menu_names(self, obj):
        return (_("Tool settings"), _("Find Duplicates tool"))

    def on_help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""

        display_help(WIKI_HELP_PAGE, WIKI_HELP_SEC)

    def ancestors_of(self, p1_id, id_list):
        if (not p1_id) or (p1_id in id_list):
            return
        id_list.append(p1_id)
        p1 = self.db.get_person_from_handle(p1_id)
        f1_id = p1.get_main_parents_family_handle()
        if f1_id:
            f1 = self.db.get_family_from_handle(f1_id)
            self.ancestors_of(f1.get_father_handle(), id_list)
            self.ancestors_of(f1.get_mother_handle(), id_list)

    def on_merge_ok_clicked(self, obj):
        threshold = self.menu.get_model()[self.menu.get_active()][1]
        use_soundex = int(self.soundex_obj.get_active())
        try:
            self.find_potentials(threshold, use_soundex)
        except AttributeError as msg:
            RunDatabaseRepair(str(msg), parent=self.window)
            self.search_status.set_text(
                _("Search could not start. Review the database and try again.")
            )

    def find_potentials(self, thresh, use_soundex=None):
        """Start an asynchronous, cancellable duplicate candidate search."""
        if self._search_active or self._search_closed:
            return False
        if not self.dbstate.is_open() or self.dbstate.db is not self.db:
            self.search_status.set_text(
                _("Reopen this tool in the intended family tree before searching.")
            )
            return False
        if self.uistate.busy:
            self.search_status.set_text(
                _("Wait for the current operation to finish before searching.")
            )
            return False

        if use_soundex is None:
            use_soundex = self.use_soundex
        self._search_generation += 1
        generation = self._search_generation
        previous_soundex = self.use_soundex
        handles = iter(self.db.iter_person_handles())
        self.use_soundex = int(use_soundex)
        self.map = {}
        self.list = []
        self._search_active = True
        self._search_revision = self._database_revision()
        self._search_closed = False
        self._search_run = {
            "generation": generation,
            "db": self.db,
            "tree": self.dbstate.db,
            "revision": self._search_revision,
            "threshold": thresh,
            "use_soundex": int(use_soundex),
            "previous_soundex": previous_soundex,
            "phase": 1,
            "handles": handles,
            "males": {},
            "females": {},
            "map": {},
            "current_person": None,
            "remaining": None,
            "candidate_index": 0,
            "comparison_total": 0,
            "invalidated": None,
        }
        self._set_search_controls(False)
        results = self.uistate.gwm.get_item_from_id(id(DuplicatePeopleToolMatches))
        if (
            isinstance(results, DuplicatePeopleToolMatches)
            and results.tool_owner is self
        ):
            results.search_started()
        self.search_status.set_text(
            _("Searching… Results appear only after the complete search.")
        )
        try:
            self.progress = ProgressMeter(
                _("Find Duplicates"),
                _("Pass 1: Building preliminary lists"),
                can_cancel=True,
                cancel_callback=self._cancel_progress,
                parent=self.window,
            )
            self.progress.set_pass(
                _("Pass 1: Building preliminary lists"),
                self.db.get_number_of_people(),
            )
        except Exception:
            self._search_run = None
            self._search_active = False
            self._set_search_controls(True)
            results = self.uistate.gwm.get_item_from_id(id(DuplicatePeopleToolMatches))
            if (
                isinstance(results, DuplicatePeopleToolMatches)
                and results.tool_owner is self
            ):
                results.search_finished(
                    _(
                        "Replacement search could not start. Previous results are retained."
                    )
                )
            raise
        if not self._search_active or self._search_run is None or self._search_closed:
            return False
        self._search_source = GLib.idle_add(self._search_batch, generation)
        return True

    def _search_batch(self, generation):
        """Process a bounded slice of either search pass on the GTK thread."""
        run = self._search_run
        if self._search_in_callback:
            return self._search_active
        if (
            not self._search_active
            or run is None
            or generation != self._search_generation
            or generation != run["generation"]
        ):
            return False

        self._search_in_callback = True
        try:
            problem = self._search_context_problem(run)
            if problem:
                self._finish_search(problem=problem)
                return False
            if self.progress.get_cancelled():
                self._finish_search(cancelled=True)
                return False

            deadline = monotonic() + SEARCH_TIME_BUDGET
            operations = 0
            while operations < SEARCH_BATCH_SIZE and monotonic() < deadline:
                if (
                    not self._search_active
                    or self._search_closed
                    or generation != self._search_generation
                    or self._search_run is not run
                ):
                    return False
                problem = self._search_context_problem(run)
                if problem:
                    self._finish_search(problem=problem)
                    return False
                if self.progress.get_cancelled():
                    self._finish_search(cancelled=True)
                    return False

                if run["phase"] == 1:
                    try:
                        handle = next(run["handles"])
                    except StopIteration:
                        run["phase"] = 2
                        run["handles"] = iter(run["db"].iter_person_handles())
                        run["current_person"] = None
                        self.progress.set_pass(
                            _("Pass 2: Calculating potential matches"),
                            run["db"].get_number_of_people() + run["comparison_total"],
                        )
                        continue
                    person = run["db"].get_person_from_handle(handle)
                    key = self.gen_key(get_surnames(person.get_primary_name()))
                    groups = (
                        run["males"]
                        if person.get_gender() == Person.MALE
                        else run["females"]
                    )
                    group = groups.setdefault(key, [])
                    run["comparison_total"] += 2 * len(group)
                    group.append(handle)
                    self.progress.step()
                    operations += 1
                    continue

                if run["current_person"] is None:
                    try:
                        handle = next(run["handles"])
                    except StopIteration:
                        self._finish_search()
                        return False
                    person = run["db"].get_person_from_handle(handle)
                    key = self.gen_key(get_surnames(person.get_primary_name()))
                    groups = (
                        run["males"]
                        if person.get_gender() == Person.MALE
                        else run["females"]
                    )
                    run["current_person"] = (handle, person)
                    run["remaining"] = groups[key]
                    run["candidate_index"] = 0
                    self.progress.step()
                    operations += 1
                    continue

                handle, person = run["current_person"]
                remaining = run["remaining"]
                candidate_index = run["candidate_index"]
                if candidate_index >= len(remaining):
                    run["current_person"] = None
                    run["remaining"] = None
                    continue

                other_handle = remaining[candidate_index]
                run["candidate_index"] = candidate_index + 1
                if handle != other_handle:
                    candidates = run["map"]
                    existing = candidates.get(other_handle)
                    if existing is None or existing[0] != handle:
                        other = run["db"].get_person_from_handle(other_handle)
                        chance = self.compare_people(person, other)
                        if chance >= run["threshold"]:
                            current = candidates.get(handle)
                            if current is None or current[1] > chance:
                                candidates[handle] = (other_handle, chance)
                self.progress.step()
                operations += 1

            return True
        except AttributeError as error:
            self._finish_search(problem=error, database_repair=True)
            return False
        except Exception as error:
            LOG.exception("Duplicate candidate search failed")
            self._finish_search(problem=error)
            return False
        finally:
            self._search_in_callback = False

    def _search_context_problem(self, run):
        """Return a reason if this run no longer belongs to the active data."""
        if (
            self._search_closed
            or not self._search_active
            or self._search_run is not run
            or not self.dbstate.is_open()
            or self.dbstate.db is not run["tree"]
            or self.db is not run["db"]
        ):
            return _("The active family tree changed during duplicate search.")
        if run["revision"] != self._database_revision():
            return _(
                "Family tree records changed during duplicate search. "
                "Restart the search to review current data."
            )
        return run["invalidated"]

    def _finish_search(self, problem=None, cancelled=False, database_repair=False):
        """Discard incomplete state or publish only a completely built result."""
        run = self._search_run
        if run is None:
            return
        self._search_active = False
        self._search_run = None
        self._search_generation += 1
        source = self._search_source
        self._search_source = 0
        if source and not self._search_in_callback:
            GLib.source_remove(source)
        progress = getattr(self, "progress", None)
        self.progress = None
        if progress:
            progress.close()
        if self._search_closed:
            return
        self._set_search_controls(True)
        if (
            problem is None
            and not cancelled
            and (
                not self.dbstate.is_open()
                or self.dbstate.db is not run["tree"]
                or self.db is not run["db"]
                or run["revision"] != self._database_revision()
                or run["invalidated"]
            )
        ):
            problem = _(
                "The original tree or saved search dependencies changed before the completed result could open. Rerun the search in the intended tree."
            )

        if problem is not None or cancelled:
            self.use_soundex = run["previous_soundex"]
            self.search_status.set_text(
                _("Search cancelled. Incomplete results were discarded.")
                if cancelled
                else _("Search stopped. No partial results were opened.")
            )
            results = self.uistate.gwm.get_item_from_id(id(DuplicatePeopleToolMatches))
            if (
                isinstance(results, DuplicatePeopleToolMatches)
                and results.tool_owner is self
            ):
                results.search_finished(
                    _("Replacement search cancelled. Previous results are retained.")
                    if cancelled
                    else _("Replacement search stopped. Previous results are retained.")
                )
            if problem is not None:
                if database_repair:
                    RunDatabaseRepair(str(problem), parent=self.window)
                else:
                    ErrorDialog(
                        _("Could not finish duplicate search"),
                        str(problem),
                        parent=self.window,
                    )
            return

        self.use_soundex = run["use_soundex"]
        self.map = run["map"]
        self.list = sorted(self.map)
        self.length = len(self.list)
        self.options.handler.options_dict["threshold"] = run["threshold"]
        self.options.handler.options_dict["soundex"] = run["use_soundex"]
        defaults_saved = True
        try:
            self.options.handler.save_options()
        except Exception:
            defaults_saved = False
            LOG.exception("Completed duplicate search defaults could not be saved")
        self._completed_search = {
            key: run[key]
            for key in (
                "tree",
                "db",
                "revision",
                "threshold",
                "use_soundex",
            )
        }
        self.search_status.set_text(
            _("Search complete.")
            if defaults_saved
            else _("Search complete; its defaults could not be saved.")
        )
        self._open_match_results()
        if not self.map:
            OkDialog(
                _("No matches found"),
                _("No potential duplicate people were found"),
                parent=self.window,
            )
            return

    def _open_match_results(self):
        """Open the existing native merge-candidate review window."""
        existing = self.uistate.gwm.get_item_from_id(id(DuplicatePeopleToolMatches))
        if isinstance(existing, DuplicatePeopleToolMatches):
            if existing.tool_owner is self:
                existing.replace_results(self.map, self._completed_search)
            else:
                self.search_status.set_text(
                    _(
                        "A candidate review from another tool instance is still open. Close that review before opening these results."
                    )
                )
            existing._present()
            return
        try:
            DuplicatePeopleToolMatches(
                self.dbstate,
                self.uistate,
                self.track,
                self.list,
                self.map,
                self.update,
                search=self._completed_search,
                tool_owner=self,
            )
        except WindowActiveError:
            pass

    def _cancel_progress(self, *args):
        """Mark cancellation and keep the progress dialog until cleanup."""
        progress = getattr(self, "progress", None)
        if progress:
            progress.handle_cancel(*args)
        return True

    def _set_search_controls(self, enabled):
        """Prevent overlapping runs while retaining selected options."""
        for control in getattr(self, "search_controls", ()):
            control.set_sensitive(enabled)

    def _database_revision(self):
        return self._search_revision

    def _record_data_changed(self, *args):
        self._search_revision += 1

    def _database_state_changed(self, db=None):
        run = self._search_run
        if run is not None and db is not run["tree"]:
            run["invalidated"] = _(
                "The active family tree changed during duplicate search."
            )

    def _no_database(self, *args):
        run = self._search_run
        if run is not None:
            run["invalidated"] = _("The family tree closed during duplicate search.")

    def _connect_search_signals(self):
        """Track tree lifetime and records used by the duplicate scores."""
        for signal, callback in (
            ("database-changed", self._database_state_changed),
            ("no-database", self._no_database),
        ):
            signal_id = self.dbstate.connect(signal, callback)
            if signal_id:
                self._search_dbstate_handlers.append(signal_id)
        for kind in ("person", "family", "event", "place"):
            for action in ("add", "update", "delete", "rebuild"):
                signal_id = self.db.connect(
                    "%s-%s" % (kind, action), self._record_data_changed
                )
                if signal_id:
                    self._search_db_handlers.append(signal_id)

    def clean_up(self):
        """Stop pending search work and release tree signal handlers."""
        self._search_closed = True
        self._search_generation += 1
        source = self._search_source
        self._search_source = 0
        if source and not self._search_in_callback:
            GLib.source_remove(source)
        self._search_active = False
        self._search_run = None
        progress = getattr(self, "progress", None)
        self.progress = None
        if progress and not self._search_in_callback:
            progress.close()
        for signal_id in self._search_db_handlers:
            self.db.disconnect(signal_id)
        for signal_id in self._search_dbstate_handlers:
            self.dbstate.disconnect(signal_id)
        self._search_db_handlers = []
        self._search_dbstate_handlers = []
        super().clean_up()

    def gen_key(self, val):
        if self.use_soundex:
            try:
                return soundex(val)
            except UnicodeEncodeError:
                return val
        else:
            return val

    def compare_people(self, p1, p2):
        name1 = p1.get_primary_name()
        name2 = p2.get_primary_name()

        chance = self.name_match(name1, name2)
        if chance == -1:
            return -1

        birth1_ref = p1.get_birth_ref()
        if birth1_ref:
            birth1 = self.db.get_event_from_handle(birth1_ref.ref)
        else:
            birth1 = Event()

        death1_ref = p1.get_death_ref()
        if death1_ref:
            death1 = self.db.get_event_from_handle(death1_ref.ref)
        else:
            death1 = Event()

        birth2_ref = p2.get_birth_ref()
        if birth2_ref:
            birth2 = self.db.get_event_from_handle(birth2_ref.ref)
        else:
            birth2 = Event()

        death2_ref = p2.get_death_ref()
        if death2_ref:
            death2 = self.db.get_event_from_handle(death2_ref.ref)
        else:
            death2 = Event()

        value = self.date_match(birth1.get_date_object(), birth2.get_date_object())
        if value == -1:
            return -1
        chance += value

        value = self.date_match(death1.get_date_object(), death2.get_date_object())
        if value == -1:
            return -1
        chance += value

        value = self.place_match(birth1.get_place_handle(), birth2.get_place_handle())
        if value == -1:
            return -1
        chance += value

        value = self.place_match(death1.get_place_handle(), death2.get_place_handle())
        if value == -1:
            return -1
        chance += value

        ancestors = []
        self.ancestors_of(p1.get_handle(), ancestors)
        if p2.get_handle() in ancestors:
            return -1

        ancestors = []
        self.ancestors_of(p2.get_handle(), ancestors)
        if p1.get_handle() in ancestors:
            return -1

        f1_id = p1.get_main_parents_family_handle()
        f2_id = p2.get_main_parents_family_handle()

        if f1_id and f2_id:
            f1 = self.db.get_family_from_handle(f1_id)
            f2 = self.db.get_family_from_handle(f2_id)
            dad1_id = f1.get_father_handle()
            if dad1_id:
                dad1 = get_name_obj(self.db.get_person_from_handle(dad1_id))
            else:
                dad1 = None
            dad2_id = f2.get_father_handle()
            if dad2_id:
                dad2 = get_name_obj(self.db.get_person_from_handle(dad2_id))
            else:
                dad2 = None

            value = self.name_match(dad1, dad2)

            if value == -1:
                return -1

            chance += value

            mom1_id = f1.get_mother_handle()
            if mom1_id:
                mom1 = get_name_obj(self.db.get_person_from_handle(mom1_id))
            else:
                mom1 = None
            mom2_id = f2.get_mother_handle()
            if mom2_id:
                mom2 = get_name_obj(self.db.get_person_from_handle(mom2_id))
            else:
                mom2 = None

            value = self.name_match(mom1, mom2)
            if value == -1:
                return -1

            chance += value

        for f1_id in p1.get_family_handle_list():
            f1 = self.db.get_family_from_handle(f1_id)
            for f2_id in p2.get_family_handle_list():
                f2 = self.db.get_family_from_handle(f2_id)
                if p1.get_gender() == Person.FEMALE:
                    father1_id = f1.get_father_handle()
                    father2_id = f2.get_father_handle()
                    if father1_id and father2_id:
                        if father1_id == father2_id:
                            chance += 1
                        else:
                            father1 = self.db.get_person_from_handle(father1_id)
                            father2 = self.db.get_person_from_handle(father2_id)
                            fname1 = get_name_obj(father1)
                            fname2 = get_name_obj(father2)
                            value = self.name_match(fname1, fname2)
                            if value != -1:
                                chance += value
                else:
                    mother1_id = f1.get_mother_handle()
                    mother2_id = f2.get_mother_handle()
                    if mother1_id and mother2_id:
                        if mother1_id == mother2_id:
                            chance += 1
                        else:
                            mother1 = self.db.get_person_from_handle(mother1_id)
                            mother2 = self.db.get_person_from_handle(mother2_id)
                            mname1 = get_name_obj(mother1)
                            mname2 = get_name_obj(mother2)
                            value = self.name_match(mname1, mname2)
                            if value != -1:
                                chance += value
        return chance

    def name_compare(self, s1, s2):
        if self.use_soundex:
            try:
                return compare(s1, s2)
            except UnicodeEncodeError:
                return s1 == s2
        else:
            return s1 == s2

    def date_match(self, date1, date2):
        if date1.is_empty() or date2.is_empty():
            return 0
        if date1.is_equal(date2):
            return 1

        if date1.is_compound() or date2.is_compound():
            return self.range_compare(date1, date2)

        if date1.get_year() == date2.get_year():
            if date1.get_month() == date2.get_month():
                return 0.75
            if not date1.get_month_valid() or not date2.get_month_valid():
                return 0.75
            else:
                return -1
        else:
            return -1

    def range_compare(self, date1, date2):
        start_date_1 = date1.get_start_date()[0:3]
        start_date_2 = date2.get_start_date()[0:3]
        stop_date_1 = date1.get_stop_date()[0:3]
        stop_date_2 = date2.get_stop_date()[0:3]
        if date1.is_compound() and date2.is_compound():
            if (
                start_date_2 <= start_date_1 <= stop_date_2
                or start_date_1 <= start_date_2 <= stop_date_1
                or start_date_2 <= stop_date_1 <= stop_date_2
                or start_date_1 <= stop_date_2 <= stop_date_1
            ):
                return 0.5
            else:
                return -1
        elif date2.is_compound():
            if start_date_2 <= start_date_1 <= stop_date_2:
                return 0.5
            else:
                return -1
        else:
            if start_date_1 <= start_date_2 <= stop_date_1:
                return 0.5
            else:
                return -1

    def name_match(self, name, name1):
        if not name1 or not name:
            return 0

        srn1 = get_surnames(name)
        sfx1 = name.get_suffix()
        srn2 = get_surnames(name1)
        sfx2 = name1.get_suffix()

        if not self.name_compare(srn1, srn2):
            return -1
        if sfx1 != sfx2:
            if sfx1 != "" and sfx2 != "":
                return -1

        if name.get_first_name() == name1.get_first_name():
            return 1
        else:
            list1 = name.get_first_name().split()
            list2 = name1.get_first_name().split()

            if len(list1) < len(list2):
                return self.list_reduce(list1, list2)
            else:
                return self.list_reduce(list2, list1)

    def place_match(self, p1_id, p2_id):
        if p1_id == p2_id:
            return 1

        if not p1_id:
            name1 = ""
        else:
            p1 = self.db.get_place_from_handle(p1_id)
            name1 = p1.get_title()

        if not p2_id:
            name2 = ""
        else:
            p2 = self.db.get_place_from_handle(p2_id)
            name2 = p2.get_title()

        if not (name1 and name2):
            return 0
        if name1 == name2:
            return 1

        list1 = name1.replace(",", " ").split()
        list2 = name2.replace(",", " ").split()

        value = 0
        for name in list1:
            for name2 in list2:
                if name == name2:
                    value += 0.5
                elif name[0] == name2[0] and self.name_compare(name, name2):
                    value += 0.25
        return min(value, 1) if value else -1

    def list_reduce(self, list1, list2):
        value = 0
        for name in list1:
            for name2 in list2:
                if is_initial(name) and name[0] == name2[0]:
                    value += 0.25
                elif is_initial(name2) and name2[0] == name[0]:
                    value += 0.25
                elif name == name2:
                    value += 0.5
                elif name[0] == name2[0] and self.name_compare(name, name2):
                    value += 0.25
        return min(value, 1) if value else -1

    def __dummy(self, obj):
        """dummy callback, needed because a shared glade file is used for
        both toplevel windows and all signals must be handled.
        """
        pass


# -------------------------------------------------------------------------
#
# DuplicatePeopleToolMatches
#
# -------------------------------------------------------------------------
class DuplicatePeopleToolMatches(ManagedWindow):
    """Review search candidates within their captured native tree and settings."""

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int],
        the_list: list[PersonHandle],
        the_map: dict[PersonHandle, tuple[PersonHandle, float]],
        callback: Any,
        *,
        search: dict[str, Any] | None = None,
        tool_owner: Any = None,
    ) -> None:
        """Retain a complete result and offer read-only identity comparison."""
        ManagedWindow.__init__(self, uistate, track, self.__class__)
        self.dbstate = dbstate
        self.tool_owner = tool_owner
        self.search = dict(search or {})
        self.tree = self.search.get("tree", dbstate.db)
        self.db = self.search.get("db", self.tree)
        self.map = dict(the_map)
        self.length = len(the_list)
        self.update = callback
        self.dellist: set[PersonHandle] = set()
        self.stale = not bool(search)
        self.retired = False
        self.searching = False
        self.closed = False
        self.notice = ""
        self.connections = []
        self._refresh_source = 0
        self._selected_pair: tuple[PersonHandle, PersonHandle] | None = None
        self._family_limits = [20, 20]

        top = Glade(toplevel="mergelist")
        self.set_window(top.toplevel, top.get_object("title1"), _("Potential Merges"))
        self.setup_configs("interface.duplicatepeopletoolmatches", 960, 680)
        self.window.connect("focus-in-event", self.cb_review_focus)
        self.mlist = top.get_object("mlist")
        self.merge_button = top.get_object("button7")
        top.connect_signals(
            {
                "destroy_passed_object": self.close,
                "on_do_merge_clicked": self.on_do_merge_clicked,
                "on_help_show_clicked": self.on_help_clicked,
                "on_delete_show_event": self.close,
                "on_merge_ok_clicked": self.__dummy,
                "on_help_clicked": self.__dummy,
                "on_delete_merge_event": self.__dummy,
                "on_delete_event": self.__dummy,
            }
        )
        self.context_label = self._label("")
        self.status_label = self._label("")
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        controls.pack_start(self.context_label, False, False, 0)
        controls.pack_start(self.status_label, False, False, 0)
        self.rerun_button = Gtk.Button(label=_("Rerun this search"))
        self.rerun_button.set_halign(Gtk.Align.START)
        self.rerun_button.connect("clicked", self.cb_rerun)
        controls.pack_start(self.rerun_button, False, False, 0)
        content = top.get_object("vbox5")
        content.pack_start(controls, False, False, 0)
        content.reorder_child(controls, 1)
        self.summaries = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self.summaries.connect("size-allocate", self.cb_summary_size)
        self.summary_scroll = Gtk.ScrolledWindow()
        self.summary_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        self.summary_scroll.set_min_content_height(220)
        self.summary_scroll.add(self.summaries)
        content.pack_start(self.summary_scroll, True, True, 0)
        mtitles = [
            (_("Search rating"), 3, 95),
            (_("First Person · ID"), 1, 240),
            (_("Second Person · ID"), 2, 240),
            ("", -1, 0),
        ]
        self.list = ListModel(self.mlist, mtitles, event_func=self.on_do_merge_clicked)
        self.list.selection.connect("changed", self.cb_selected)
        self.mlist.connect("row-activated", self.cb_activated)
        for kind in ("person", "family", "event", "place"):
            for action in ("add", "update", "delete", "rebuild"):
                ident = self.db.connect(
                    "%s-%s" % (kind, action), self.cb_records_changed
                )
                self.connections.append((self.db, ident))
        for signal, handler in (
            ("database-changed", self.cb_tree_changed),
            ("no-database", self.cb_tree_closed),
        ):
            ident = self.dbstate.connect(signal, handler)
            self.connections.append((self.dbstate, ident))
        self.redraw()
        self.show()

    @staticmethod
    def _label(text: str) -> Gtk.Label:
        """Render literal selectable record text without markup interpretation."""
        label = Gtk.Label(label=text, xalign=0, yalign=0)
        label.set_line_wrap(True)
        label.set_selectable(True)
        return label

    def build_menu_names(self, obj: object) -> tuple[str, str]:
        """Keep the native Window menu's candidate-review entry."""
        return (_("Merge candidates"), _("Merge persons"))

    def on_help_clicked(self, obj: object) -> None:
        """Display the existing native duplicate-search manual."""
        display_help(WIKI_HELP_PAGE, WIKI_HELP_SEC)

    def belongs_to_tree(self) -> bool:
        """Exclude closed, replaced and previously retired tree contexts."""
        return (
            not self.closed
            and not self.retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.tree
            and self.db.is_open()
        )

    def _record(self, kind: str, handle: Any) -> Any:
        """Read only explicit references from the captured effective database."""
        if not handle or not self.belongs_to_tree():
            return None
        try:
            return getattr(self.db, "get_%s_from_handle" % kind)(handle)
        except HandleError:
            return None

    def _identity(self, handle: PersonHandle | None) -> str:
        """Describe a saved person by display name and public Gramps ID."""
        if not handle:
            return _("Not recorded")
        person = self._record("person", handle)
        return (
            _("%(name)s [%(id)s]")
            % {"name": name_displayer.display(person), "id": person.get_gramps_id()}
            if person
            else _("Referenced person unavailable")
        )

    def _event_text(self, reference: Any) -> str:
        """Display recorded event precision and date-appropriate place wording."""
        if not reference:
            return _("Not recorded")
        event = self._record("event", reference.ref)
        if event is None:
            return _("Referenced event unavailable")
        date = event.get_date_object()
        date_text = date_displayer.display(date) or _("Date not recorded")
        place_handle = event.get_place_handle()
        place = self._record("place", place_handle)
        place_text = (
            place_displayer.display(self.db, place, date=date)
            if place
            else (
                _("Referenced place unavailable")
                if place_handle
                else _("Place not recorded")
            )
        )
        return _("%(date)s · %(place)s") % {"date": date_text, "place": place_text}

    def selected_pair(self) -> tuple[PersonHandle, PersonHandle] | None:
        """Return the exact selected candidate handles, never the active person."""
        _model, node = self.list.selection.get_selected()
        return self.list.get_object(node) if node is not None else None

    def redraw(self) -> None:
        """Publish complete candidate labels while retaining surviving selection."""
        previous = self.selected_pair()
        rows = []
        if self.belongs_to_tree():
            try:
                for first, (second, rating) in self.map.items():
                    if (
                        first == second
                        or first in self.dellist
                        or second in self.dellist
                    ):
                        continue
                    person1 = self._record("person", first)
                    person2 = self._record("person", second)
                    if person1 is not None and person2 is not None:
                        rows.append(
                            (
                                [
                                    "%5.2f" % rating,
                                    self._identity(first),
                                    self._identity(second),
                                    "%012.5f" % (100 - rating),
                                ],
                                (first, second),
                            )
                        )
            except Exception:
                LOG.exception("Could not read duplicate candidate identities")
                self.stale = True
                self.notice = _(
                    "Candidate identities could not be read. Rerun the search when the original tree is available."
                )
                self.refresh_state()
                return
        self.list.clear()
        selected = None
        for values, pair in rows:
            node = self.list.add(values, pair)
            if pair == previous:
                selected = node
        if selected is not None:
            self.list.select_iter(selected)
        elif rows:
            self.list.select_row(0)
        self.refresh_state()
        self.render_selected()

    def refresh_state(self) -> None:
        """Separate search completeness, freshness and merge prerequisites."""
        threshold = self.search.get("threshold")
        soundex_label = (
            _("Enabled") if self.search.get("use_soundex") else _("Disabled")
        )
        self.context_label.set_text(
            _(
                "Threshold: %(threshold)s · Soundex: %(soundex)s. Search ratings are native weighted matching scores, not probabilities. Identity summaries show current saved records; table labels belong to the completed search."
            )
            % {
                "threshold": (
                    _val2label.get(threshold, str(threshold))
                    if threshold is not None
                    else _("Unknown")
                ),
                "soundex": soundex_label,
            }
        )
        current = self.belongs_to_tree()
        if not current:
            state = _(
                "The original family tree is no longer open. Reopen the tool in the intended tree; these results cannot be reused there."
            )
        elif self.searching:
            state = _(
                "Replacement search is running. Previous results remain available for inspection until the complete replacement is ready."
            )
        elif self.stale:
            state = _(
                "Saved search dependencies changed. Rerun this search before opening another merge review."
            )
        elif self.db.readonly:
            state = _(
                "The original tree is read-only. Inspect the saved identities; merging is unavailable."
            )
        elif self.uistate.busy:
            state = _(
                "Wait for the current operation to finish before opening merge review."
            )
        else:
            state = (
                _(
                    "%d complete search candidates. Select a pair to inspect its recorded identity context."
                )
                % self.list.count
            )
        self.status_label.set_text(
            "\n".join(text for text in (self.notice, state) if text)
        )
        pair = self.selected_pair()
        self.merge_button.set_sensitive(
            bool(
                current
                and pair
                and not self.stale
                and not self.searching
                and not self.db.readonly
                and not self.uistate.busy
            )
        )
        self.rerun_button.set_sensitive(
            bool(
                current
                and self.tool_owner
                and not self.tool_owner._search_closed
                and not self.searching
                and not self.uistate.busy
            )
        )

    def render_selected(self) -> None:
        """Read only the chosen identities and bounded explicit family links."""
        for child in self.summaries.get_children():
            child.destroy()
        pair = self.selected_pair()
        if not pair or not self.belongs_to_tree():
            self.summaries.pack_start(
                self._label(
                    _("Select a candidate pair to compare its saved identity context.")
                ),
                True,
                True,
                0,
            )
            self.summaries.show_all()
            return
        if self.uistate.busy:
            self.summaries.pack_start(
                self._label(
                    _(
                        "Wait for the current operation to finish, then select the candidate pair again."
                    )
                ),
                True,
                True,
                0,
            )
            self.summaries.show_all()
            return
        for index, handle in enumerate(pair):
            panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.summaries.pack_start(panel, True, True, 0)
            try:
                self._build_identity(panel, handle, index)
            except Exception:
                LOG.exception("Could not read selected duplicate identity context")
                self.stale = True
                panel.pack_start(
                    self._label(
                        _(
                            "This identity context could not be read completely. Rerun the search before merging."
                        )
                    ),
                    False,
                    False,
                    0,
                )
        self.refresh_state()
        self.summaries.show_all()

    def _build_identity(self, panel: Gtk.Box, handle: PersonHandle, index: int) -> None:
        """Show recorded vital facts, parents and original family membership."""
        person = self._record("person", handle)
        if person is None:
            panel.pack_start(
                self._label(_("Candidate person unavailable")), False, False, 0
            )
            self.stale = True
            return
        panel.get_accessible().set_name(
            _("First candidate identity")
            if index == 0
            else _("Second candidate identity")
        )
        panel.pack_start(self._label(self._identity(handle)), False, False, 0)
        button = Gtk.Button(label=_("Open person"))
        button.set_halign(Gtk.Align.START)
        button.connect("clicked", self.cb_open_person, handle)
        panel.pack_start(button, False, False, 0)
        for label, value in (
            (_("Recorded birth"), self._event_text(person.get_birth_ref())),
            (_("Recorded death"), self._event_text(person.get_death_ref())),
        ):
            panel.pack_start(
                self._label(
                    _("%(label)s: %(value)s") % {"label": label, "value": value}
                ),
                False,
                False,
                0,
            )
        main_handle = person.get_main_parents_family_handle()
        main = self._record("family", main_handle)
        if main:
            parents = _(
                "Main parents family [%(id)s]\nFather: %(father)s\nMother: %(mother)s"
            ) % {
                "id": main.get_gramps_id(),
                "father": self._identity(main.get_father_handle()),
                "mother": self._identity(main.get_mother_handle()),
            }
        else:
            parents = (
                _("Main parents family unavailable")
                if main_handle
                else _("Main parents family not recorded")
            )
        panel.pack_start(self._label(parents), False, False, 0)
        families = [
            (False, family) for family in person.get_parent_family_handle_list()
        ]
        families.extend((True, family) for family in person.get_family_handle_list())
        panel.pack_start(
            self._label(_("%d recorded family memberships") % len(families)),
            False,
            False,
            0,
        )
        limit = self._family_limits[index]
        for as_parent, family_handle in families[:limit]:
            family = self._record("family", family_handle)
            if family is None:
                text = _("Referenced family unavailable")
            elif not as_parent:
                text = _("Parents family [%(id)s]: %(father)s · %(mother)s") % {
                    "id": family.get_gramps_id(),
                    "father": self._identity(family.get_father_handle()),
                    "mother": self._identity(family.get_mother_handle()),
                }
            else:
                father, mother = family.get_father_handle(), family.get_mother_handle()
                partner = (
                    mother if father == handle else father if mother == handle else None
                )
                text = _(
                    "Family [%(id)s] · %(relationship)s\nRecorded partner: %(partner)s\nChild references: %(children)d"
                ) % {
                    "id": family.get_gramps_id(),
                    "relationship": str(family.get_relationship()),
                    "partner": (
                        self._identity(partner)
                        if handle in (father, mother)
                        else _(
                            "This person is not a recorded parent in the linked family"
                        )
                    ),
                    "children": len(family.get_child_ref_list()),
                }
            panel.pack_start(self._label(text), False, False, 0)
        if len(families) > limit:
            more = Gtk.Button(label=_("Show more family context"))
            more.set_halign(Gtk.Align.START)
            more.connect("clicked", self.cb_more_families, index, self._selected_pair)
            panel.pack_start(more, False, False, 0)

    def cb_more_families(
        self, button: Gtk.Button, index: int, pair_identity: Any = None
    ) -> None:
        """Continue the selected pair's family references without substituting it."""
        if self.selected_pair() == pair_identity and self.belongs_to_tree():
            self._family_limits[index] += 20
            self.render_selected()

    def cb_summary_size(self, widget: Gtk.Box, allocation: Any) -> None:
        """Stack the same identity panels when the review window is narrow."""
        orientation = (
            Gtk.Orientation.VERTICAL
            if allocation.width < 620
            else Gtk.Orientation.HORIZONTAL
        )
        if widget.get_orientation() != orientation:
            widget.set_orientation(orientation)

    def cb_selected(self, selection: Gtk.TreeSelection) -> None:
        """Reset family paging only when a different exact candidate is chosen."""
        pair = self.selected_pair()
        if pair != self._selected_pair:
            self._family_limits = [20, 20]
            self._selected_pair = pair
        self.render_selected()

    def cb_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Use the guarded native merge route for keyboard row activation."""
        self.on_do_merge_clicked(tree)

    def cb_review_focus(self, window: Gtk.Window, event: Any) -> bool:
        """Refresh busy and read-only prerequisites when the user returns."""
        if not self.closed:
            self.refresh_state()
            self.render_selected()
        return False

    def cb_open_person(self, button: Gtk.Button, handle: PersonHandle) -> None:
        """Navigate only to the explicit surviving person in the original tree."""
        if not self.belongs_to_tree() or self.uistate.busy:
            self.refresh_state()
            return
        try:
            if self._record("person", handle) is None:
                self.stale = True
                self.render_selected()
                return
            from gramps.gui.recordworkspace import open_record

            open_record(self.uistate.viewmanager, "Person", handle)
        except Exception:
            LOG.exception("Could not open duplicate candidate person")
            self.notice = _(
                "The selected person could not be opened. The search result and saved records are retained."
            )
            self.refresh_state()

    def on_do_merge_clicked(self, obj: object) -> None:
        """Recheck captured search and exact people before native merge review."""
        if (
            self.tool_owner
            and self.search.get("revision") != self.tool_owner._database_revision()
        ):
            self.stale = True
        pair = self.selected_pair()
        self.refresh_state()
        if not pair or not self.merge_button.get_sensitive():
            return
        try:
            if any(self._record("person", handle) is None for handle in pair):
                self.stale = True
                self.render_selected()
                return
            existing = self.uistate.gwm.get_item_from_id(id(MergePerson))
            if existing is not None:
                existing._present()
                self.notice = _(
                    "An existing person merge review is still open. Its choices are retained; finish or close it before opening this selected pair."
                )
                self.refresh_state()
                return
            self.p1, self.p2 = pair
            MergePerson(
                self.dbstate, self.uistate, self.track, *pair, self.on_update, True
            )
        except WindowActiveError:
            return
        except Exception:
            LOG.exception("Could not open duplicate candidate merge review")
            self.notice = _(
                "The selected pair could not open merge review. No merge was initiated; rerun the search when the original records are available."
            )
            self.stale = True
            self.refresh_state()

    def on_update(self) -> None:
        """Retire all pre-merge search ratings after a native merge completes."""
        if not self.closed:
            self.stale = True
            self.notice = _(
                "The native merge completed. Rerun this search to calculate new candidate ratings."
            )
            self.refresh_state()
            self._schedule_summary()
        if self.update:
            self.update()

    def cb_records_changed(self, *args: Any) -> None:
        """Mark dependency changes without presenting old ratings as current."""
        if not self.closed and not self.retired:
            self.stale = True
            self.refresh_state()
            self._schedule_summary()

    def _schedule_summary(self) -> None:
        """Coalesce native save signals into one selected-pair refresh."""
        if not self._refresh_source:
            self._refresh_source = GLib.idle_add(self.cb_refresh_summary)

    def cb_refresh_summary(self) -> bool:
        """Read the selected pair after native save signals have settled."""
        self._refresh_source = 0
        if not self.closed:
            self.render_selected()
        return False

    def cb_tree_changed(self, *args: Any) -> None:
        """Clear tree-local identities rather than resolve them in a new tree."""
        if self.closed:
            return
        if not self.dbstate.is_open() or self.dbstate.db is not self.tree:
            self.cb_tree_closed()

    def cb_tree_closed(self, *args: Any) -> None:
        """Retire the result on tree closure even before the state is rebound."""
        if not self.closed:
            self.retired = True
            self.stale = True
            self.map.clear()
            self.list.clear()
            self.render_selected()
            self.refresh_state()

    def search_started(self) -> None:
        """Retain the previous complete result while a replacement is running."""
        self.searching = True
        self.notice = ""
        self.refresh_state()

    def search_finished(self, message: str) -> None:
        """Describe cancellation or failure without replacing previous results."""
        self.searching = False
        self.notice = message
        self.refresh_state()

    def replace_results(
        self,
        the_map: dict[PersonHandle, tuple[PersonHandle, float]],
        search: dict[str, Any],
    ) -> None:
        """Publish only a complete same-tree replacement, keeping merge drafts."""
        if (
            self.closed
            or not self.belongs_to_tree()
            or search["tree"] is not self.tree
            or search["db"] is not self.db
        ):
            return
        self.map = dict(the_map)
        self.search = dict(search)
        self.dellist.clear()
        self.stale = False
        self.searching = False
        self.notice = _("Replacement search complete.")
        self.redraw()

    def cb_rerun(self, button: Gtk.Button) -> None:
        """Use the original threshold and Soundex in the native cancellable search."""
        if (
            not self.belongs_to_tree()
            or not self.tool_owner
            or self.tool_owner._search_closed
            or self.uistate.busy
        ):
            self.refresh_state()
            return
        try:
            started = self.tool_owner.find_potentials(
                self.search["threshold"], self.search["use_soundex"]
            )
            if not started:
                self.notice = _(
                    "The replacement search could not start. Previous results are retained."
                )
                self.refresh_state()
        except Exception:
            LOG.exception("Could not restart duplicate candidate search")
            self.search_finished(
                _("Replacement search could not start. Previous results are retained.")
            )

    def clean_up(self) -> None:
        """Retire pending refreshes and all original-tree observers."""
        self.closed = True
        if self._refresh_source:
            GLib.source_remove(self._refresh_source)
            self._refresh_source = 0
        for owner, ident in self.connections:
            if ident:
                owner.disconnect(ident)
        self.connections.clear()
        self.map.clear()
        self.search.clear()
        self.tool_owner = None
        super().clean_up()

    def __dummy(self, obj: object) -> None:
        """Retain shared Glade signal compatibility for the other tool window."""
        return


# -------------------------------------------------------------------------
#
#
#
# -------------------------------------------------------------------------
def name_of(p):
    if not p:
        return ""
    return "%s (%s)" % (name_displayer.display(p), p.get_handle())


def get_name_obj(person):
    if person:
        return person.get_primary_name()
    else:
        return None


def get_surnames(name):
    """Construct a full surname of the surnames"""
    return " ".join([surn.get_surname() for surn in name.get_surname_list()])


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class DuplicatePeopleToolOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)

        # Options specific for this report
        self.options_dict = {
            "soundex": 1,
            "threshold": 0.25,
        }
        self.options_help = {
            "soundex": (
                "=0/1",
                "Whether to use SoundEx codes",
                ["Do not use SoundEx", "Use SoundEx"],
                True,
            ),
            "threshold": ("=num", "Threshold for tolerance", "Floating point number"),
        }
