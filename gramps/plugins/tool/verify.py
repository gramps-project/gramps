#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2011       Paul Franklin
# Copyright (C) 2023       Oliver Lehmann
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
A plugin to verify the data against user-adjusted tests.
This is the research tool, not the low-level data ingerity check.

Note that this tool has an old heritage (20-Oct-2002 at least) and
so there are vestages of earlier ways of doing things which have not
been converted to a more-modern way.  For instance the way the tool
options are defined (and read in) is not done the way it would be now.
"""

# pylint: disable=not-callable
# pylint: disable=no-self-use

# ------------------------------------------------------------------------
#
# standard python modules
#
# ------------------------------------------------------------------------

import os
import stat
import logging
import tempfile
from time import monotonic
from collections.abc import Iterator
from typing import Any
import pickle
import statistics
from hashlib import md5, sha256
from pathlib import Path
from weakref import ReferenceType, ref

# ------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# ------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GObject, GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gen.errors import WindowActiveError
from gramps.gen.const import URL_MANUAL_PAGE, USER_DATA_VERSION
from gramps.gen.lib import (
    ChildRef,
    ChildRefType,
    EventRoleType,
    EventType,
    FamilyRelType,
    NameType,
    Person,
)
from gramps.gen.lib.family import Family
from gramps.gen.lib.serialize import read_legacy_value
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gen.db.base import DbReadBase
from gramps.gen.lib.date import Today
from gramps.gui.editors import EditPerson, EditFamily
from gramps.gen.utils.db import family_name
from gramps.gen.utils.lru import LRU
from gramps.gui.display import display_help
from gramps.gui.managedwindow import ManagedWindow
from gramps.gen.updatecallback import UpdateCallback
from gramps.gui.plug import tool
from gramps.gui.glade import Glade
from gramps.gui.utils import ProgressMeter

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)

WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Verify_the_Data", "manual")


# -------------------------------------------------------------------------
#
# temp storage and related functions
#
# -------------------------------------------------------------------------
class VerifyFamily:
    def __init__(self, db: DbReadBase, family: Family | None) -> None:
        """Collect available family evidence without assuming both parents exist."""
        self.handle = ""
        self.marr_date = 0
        self.divo_date = 0
        self.events_in_wrong_order = False
        self.events_of_type_unknown = False
        self.name = ""
        self.mother_handle: PersonHandle | None = None
        self.father_handle: PersonHandle | None = None
        self.gramps_id = ""
        self.child_ref_list: list[ChildRef] = []
        self.relationship = None

        if family is None:
            return

        self.handle = family.get_handle()
        self.name = family_name(family, db)
        self.mother_handle = family.get_mother_handle()
        self.father_handle = family.get_father_handle()
        self.gramps_id = family.get_gramps_id() or ""
        self.child_ref_list = family.get_child_ref_list()
        self.relationship = family.get_relationship()

        prev_date = 0
        for event_ref in family.get_event_ref_list():
            if not event_ref.ref:
                continue
            event = db.get_event_from_handle(event_ref.ref)
            if event is None:
                continue
            date_obj = event.get_date_object()
            if date_obj and date_obj.get_day() != 0 and date_obj.get_month() != 0:
                if prev_date > date_obj.get_sort_value() > 0:
                    self.events_in_wrong_order = True
                prev_date = date_obj.get_sort_value()

            if event_ref.get_role() == EventRoleType.UNKNOWN:
                self.events_of_type_unknown = True
                continue
            if (
                event_ref.get_role() == EventRoleType.FAMILY
                or event_ref.get_role() == EventRoleType.PRIMARY
            ):
                etype = event.get_type()
                date_obj = event.get_date_object()
                if etype == EventType.MARRIAGE:
                    self.marr_date = date_obj.get_sort_value()
                elif etype == EventType.DIVORCE:
                    self.divo_date = date_obj.get_sort_value()

    def get_marriage_date(self):
        return self.marr_date

    def get_divorce_date(self):
        return self.divo_date

    def get_mother_handle(self):
        return self.mother_handle

    def get_father_handle(self):
        return self.father_handle

    def is_events_of_type_unknown(self):
        return self.events_of_type_unknown

    def is_events_in_wrong_order(self):
        return self.events_in_wrong_order

    def get_name(self):
        return self.name

    def get_child_ref_list(self):
        return self.child_ref_list

    def get_relationship(self):
        return self.relationship

    def get_handle(self):
        return self.handle


class VerifyPerson:
    def __init__(self, db: DbReadBase | None, person: Person | None) -> None:
        """Prepare an empty verification record for a missing or filtered person."""
        self.handle = ""
        self.birth_date = [0, 0]
        self.death_date = [0, 0]
        self.bapt_date = [0, 0]
        self.bury_date = [0, 0]
        self.death = False
        self.birth_date_invalid = False
        self.death_date_invalid = False
        self.events_of_type_unknown = False
        self.name = ""
        self.surname = ""
        self.name_type = NameType(NameType.UNKNOWN)
        self.gramps_id = ""
        self.gender = Person.UNKNOWN
        self.family_handle_list: list[FamilyHandle] = []
        self.parent_family_handle_list: list[FamilyHandle] = []
        self.events_in_wrong_order = False

        if person is None or db is None:
            return

        self.handle = person.get_handle()
        self.name = person.get_primary_name().get_name()
        self.surname = person.get_primary_name().get_surname()
        self.gramps_id = person.get_gramps_id() or ""
        self.gender = person.get_gender()
        self.family_handle_list = person.get_family_handle_list()
        self.parent_family_handle_list = person.get_parent_family_handle_list()
        self.death = bool(person.get_death_ref())
        self.name_type = person.get_primary_name().get_type()

        prev_date = 0
        for event_ref in person.get_event_ref_list():
            if not event_ref.ref:
                continue
            event = db.get_event_from_handle(event_ref.ref)
            if event is None:
                continue
            date_obj = event.get_date_object()
            if date_obj and date_obj.get_day() != 0 and date_obj.get_month() != 0:
                if prev_date > date_obj.get_sort_value() > 0:
                    self.events_in_wrong_order = True
                prev_date = date_obj.get_sort_value()

            if event and event_ref.get_role() == EventRoleType.UNKNOWN:
                self.events_of_type_unknown = True
                continue
            if event and event_ref.get_role() == EventRoleType.PRIMARY:
                etype = event.get_type()
                date_obj = event.get_date_object()
                if date_obj:
                    if date_obj.get_day() == 0 or date_obj.get_month() == 0:
                        exact_date = 0
                    else:
                        exact_date = date_obj.get_sort_value()

                    if etype == EventType.BAPTISM or (
                        etype == EventType.CHRISTEN and self.bapt_date[1] == 0
                    ):
                        self.bapt_date[0] = exact_date
                        self.bapt_date[1] = date_obj.get_sort_value()
                    elif etype == EventType.BURIAL:
                        self.bury_date[0] = exact_date
                        self.bury_date[1] = date_obj.get_sort_value()
                    elif etype == EventType.BIRTH:
                        if not date_obj.get_valid():
                            self.birth_date_invalid = True
                        self.birth_date[0] = exact_date
                        self.birth_date[1] = date_obj.get_sort_value()
                    elif etype == EventType.DEATH:
                        if not date_obj.get_valid():
                            self.death_date_invalid = True
                        self.death_date[0] = exact_date
                        self.death_date[1] = date_obj.get_sort_value()

    def get_birth_date(self, estimate=False):
        return self.birth_date[int(estimate)]

    def get_death_date(self, estimate=False):
        return self.death_date[int(estimate)]

    def get_bapt_date(self, estimate=False):
        return self.bapt_date[int(estimate)]

    def get_bury_date(self, estimate=False):
        return self.bury_date[int(estimate)]

    def get_name(self):
        return self.name

    def get_surname(self):
        return self.surname

    def get_name_type(self):
        return self.name_type

    def get_family_handle_list(self):
        return self.family_handle_list

    def get_gender(self):
        return self.gender

    def get_parent_family_handle_list(self):
        return self.parent_family_handle_list

    def get_death(self):
        return self.death

    def is_birth_date_invalid(self):
        return self.birth_date_invalid

    def is_death_date_invalid(self):
        return self.death_date_invalid

    def is_events_of_type_unknown(self):
        return self.events_of_type_unknown

    def is_events_in_wrong_order(self):
        return self.events_in_wrong_order

    def get_gramps_id(self):
        return self.gramps_id

    def get_handle(self):
        return self.handle


_person_cache_size = 20000
_family_cache_size = 10000
_person_cache: LRU[tuple[ReferenceType[DbReadBase], PersonHandle], VerifyPerson] = LRU(
    _person_cache_size + 1
)
_family_cache: LRU[tuple[ReferenceType[DbReadBase], FamilyHandle], VerifyFamily] = LRU(
    _family_cache_size + 1
)
_today = Today().get_sort_value()


def find_person(db: DbReadBase, handle: PersonHandle) -> VerifyPerson:
    """find a person, given a handle"""
    key = (ref(db), handle)
    if key not in _person_cache:
        person = db.get_person_from_handle(handle)
        verify_person = VerifyPerson(db, person)
        _person_cache[key] = verify_person
    return _person_cache[key]


def find_family(db: DbReadBase, handle: FamilyHandle) -> VerifyFamily:
    """find a family, given a handle"""
    key = (ref(db), handle)
    if key not in _family_cache:
        family = db.get_family_from_handle(handle)
        verify_family = VerifyFamily(db, family)
        _family_cache[key] = verify_family
    return _family_cache[key]


def preload_person_cache(db: DbReadBase) -> None:
    """puts all existing people in the cache"""
    for person in db.iter_people():
        verify_person = VerifyPerson(db, person)
        _person_cache[ref(db), person.get_handle()] = verify_person


def preload_family_cache(db: DbReadBase) -> None:
    """puts all existing families in the cache"""
    for family in db.iter_families():
        verify_family = VerifyFamily(db, family)
        _family_cache[ref(db), family.get_handle()] = verify_family


def clear_cache() -> None:
    """clear the cache"""
    _person_cache.clear()
    _family_cache.clear()


# -------------------------------------------------------------------------
#
# helper functions
#
# -------------------------------------------------------------------------
def get_age_at_death(person, estimate):
    """get a person's age at death"""
    birth_date = person.get_birth_date(estimate)
    death_date = person.get_death_date(estimate)
    if (birth_date > 0) and (death_date > 0):
        return death_date - birth_date
    return 0


def get_father(db, family):
    """get a family's father"""
    if not family:
        return VerifyPerson(None, None)
    father_handle = family.get_father_handle()
    if father_handle:
        return find_person(db, father_handle)
    return VerifyPerson(None, None)


def get_mother(db, family):
    """get a family's mother"""
    if not family:
        return VerifyPerson(None, None)
    mother_handle = family.get_mother_handle()
    if mother_handle:
        return find_person(db, mother_handle)
    return VerifyPerson(None, None)


def get_child_birth_dates(db, family, estimate):
    """get a family's children's birth dates"""
    dates = []
    for child_ref in family.get_child_ref_list():
        child = find_person(db, child_ref.ref)
        child_birth_date = child.get_birth_date(estimate)
        if child_birth_date > 0:
            dates.append(child_birth_date)
    return dates


def get_n_children(db, person):
    """get the number of a family's children"""
    number = 0
    for family_handle in person.get_family_handle_list():
        family = find_family(db, family_handle)
        if family:
            number += len(family.get_child_ref_list())
    return number


# -------------------------------------------------------------------------
#
# Actual tool
#
# -------------------------------------------------------------------------
class Verify(tool.Tool, ManagedWindow, UpdateCallback):
    """
    A plugin to verify the data against user-adjusted tests.
    This is the research tool, not the low-level data integrity check.
    """

    def __init__(self, dbstate, user, options_class, name, callback=None):
        """initialize things"""
        uistate = user.uistate
        self.label = _("Data Verify tool")
        self.v_r = None
        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        if uistate:
            UpdateCallback.__init__(self, self.uistate.pulse_progressbar)

        self.dbstate = dbstate
        self._closed = False
        self._retired = False
        self._revision = 0
        self._generation = 0
        self._source = 0
        self._in_batch = False
        self._reading = False
        self._pending: list[Any] = []
        self._handlers: list[tuple[Any, int]] = []
        self._run: dict[str, Any] | None = None
        self.progress: ProgressMeter | None = None
        if uistate:
            self.init_gui()
        else:
            self.add_results = self.add_results_cli
            self.run_the_tool(cli=True)

    def add_results_cli(self, results):
        """print data for the user, no GUI"""
        msg, gramps_id, name, the_type, rule_id, severity, handle = results
        severity_str = "S"
        if severity == Rule.WARNING:
            severity_str = "W"
        elif severity == Rule.ERROR:
            severity_str = "E"
        # Translators: needed for French+Arabic, ignore otherwise
        print(
            _("%(severity)s: %(msg)s, %(type)s: %(gid)s, %(name)s")
            % {
                "severity": severity_str,
                "msg": msg,
                "type": the_type,
                "gid": gramps_id,
                "name": name,
            }
        )

    def init_gui(self):
        """Draw dialog and make it handle everything"""
        self.v_r = None
        self.top = Glade()
        self.top.connect_signals(
            {
                "destroy_passed_object": self.close,
                "on_help_clicked": self.on_help_clicked,
                "on_verify_ok_clicked": self.on_apply_clicked,
                "on_delete_event": self.close,
            }
        )

        window = self.top.toplevel
        self.set_window(window, self.top.get_object("title"), self.label)
        self.setup_configs("interface.verify", 650, 400)

        o_dict = self.options.handler.options_dict
        for option in o_dict:
            if option in ["estimate_age", "invdate"]:
                self.top.get_object(option).set_active(o_dict[option])
            else:
                self.top.get_object(option).set_value(o_dict[option])
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.window.get_content_area().pack_start(self.status, False, False, 8)
        self.status.set_text(
            _(
                "Run reads research heuristics only. Findings never repair records automatically."
            )
        )
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (self.uistate, ("nameformat-changed",), self.cb_saved_records),
            (
                self.db,
                tuple(
                    "%s-%s" % (category, action)
                    for category in ("person", "family", "event")
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_saved_records,
            ),
        ):
            for signal in signals:
                key = source.connect(signal, callback)
                if key is not None:
                    self._handlers.append((source, key))
        self.show()

    def build_menu_names(self, obj):
        """build the menu names"""
        return (_("Tool settings"), self.label)

    def on_help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def same_tree(self) -> bool:
        """Require the original open database and tool lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def close(self, *obj: Any) -> bool:
        """Preserve an unsaved result-mark draft on explicit settings-window close."""
        if self._closed:
            return True
        result = self.v_r
        if result is not None and not result._closed and not result._retired:
            if result._result_revision is not None and not result.save_ignored(
                result.get_new_marking()
            ):
                message = _(
                    "Finding marks could not be saved. Both windows remain open; select Save marks to retry."
                )
                self.status.set_text(message)
                result.status.set_text(message)
                return True
            result._parent_close = True
        ManagedWindow.close(self, *obj)
        return True

    def on_apply_clicked(self, obj: Any) -> None:
        """Stage a complete research review while retaining the previous findings."""
        if self._run is not None or not self.same_tree():
            return
        if self.uistate.busy:
            self.status.set_text(
                _("Wait for the current operation before running research checks.")
            )
            return
        options = self.options.handler.options_dict
        for option in options:
            widget = self.top.get_object(option)
            options[option] = (
                widget.get_active()
                if option in ("estimate_age", "invdate")
                else widget.get_value_as_int()
            )
        self._generation += 1
        try:
            if self.v_r is None:
                self.v_r = VerifyResults(
                    self.dbstate, self.uistate, self.track, self.top, self.close, self
                )
                self.v_r.load_ignored(self.db.full_name)
            marks = (
                self.v_r.get_new_marking()
                if self.v_r._result_revision is not None
                else self.v_r.ignores
            )
            run = {
                "generation": self._generation,
                "revision": self._revision,
                "options": dict(options),
                "cancelled": False,
                "processed": 0,
                "model": self.v_r.new_model(),
                "parents": {},
                "marks": marks,
            }
            run["iterator"] = self.scan_records(run["options"])
            self._run = run
            self.add_results = self.v_r.add_results
            self.v_r._staging = run
            self.v_r.set_reading(True)
            self.top.get_object("button4").set_sensitive(False)
            self.status.set_text(
                _(
                    "Reading native research heuristics. Previous complete findings remain inspectable."
                )
            )
            self.options.handler.save_options()
            progress = ProgressMeter(
                self.label,
                _("Reading research findings"),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            progress.set_pass(
                _("Reading Person and Family rules"),
                self.db.get_number_of_people() + self.db.get_number_of_families(),
            )
            if self._run is run:
                self._source = GLib.idle_add(self.cb_scan_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native research verification")
            self.finish_scan(
                _(
                    "The research read could not start. Previous complete findings remain."
                )
            )

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel between native record/rule reads without changing records."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def scan_problem(self, run: dict[str, Any]) -> str:
        """Require one original tree, saved revision and captured rule-option set."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original tree closed or changed.")
        if run["revision"] != self._revision:
            return _(
                "Saved records or name display changed. Run again for current findings."
            )
        for option, value in run["options"].items():
            widget = self.top.get_object(option)
            current = (
                widget.get_active()
                if option in ("estimate_age", "invdate")
                else widget.get_value_as_int()
            )
            if current != value:
                return _(
                    "Research options changed during the read. Run again with the intended options."
                )
        return ""

    def cb_scan_batch(self, generation: int) -> bool:
        """Prepare bounded native record slices and publish no partial findings."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        progress = self.progress
        if progress is None:
            self.finish_scan(_("The progress window closed before the scan finished."))
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.scan_problem(run)
                if problem or run["cancelled"]:
                    self.finish_scan(problem, run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        stage = next(run["iterator"])
                    finally:
                        self._reading = False
                        pending, self._pending = self._pending, []
                        for iterator in pending:
                            iterator.close()
                except StopIteration:
                    self.finish_scan()
                    return False
                if self._run is not run or self._closed:
                    return False
                if stage in ("person", "family"):
                    run["processed"] += 1
                    progress.step()
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            progress.set_header(
                _("%(records)d records checked; %(groups)d finding groups prepared")
                % {"records": run["processed"], "groups": len(run["parents"])}
            )
            return self._run is run
        except Exception:
            LOG.warning("Native research verification could not finish")
            self.finish_scan(
                _(
                    "A native record or research rule failed. Previous complete findings remain."
                )
            )
            return False
        finally:
            self._in_batch = False

    def finish_scan(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish only a complete unchanged review and release temporary caches."""
        run, self._run = self._run, None
        source, self._source = self._source, 0
        if source:
            GLib.source_remove(source)
        progress, self.progress = self.progress, None
        if progress is not None:
            progress.close()
        if run is not None:
            if self._reading:
                self._pending.append(run["iterator"])
            else:
                run["iterator"].close()
                clear_cache()
        if self.v_r is not None:
            self.v_r._staging = None
        if self._closed:
            return
        self.top.get_object("button4").set_sensitive(self.same_tree())
        if self.v_r is not None:
            self.v_r.set_reading(False)
        if self._retired:
            self.status.set_text(
                _(
                    "The original tree closed or changed. Reopen this tool in the intended tree."
                )
            )
            return
        if run is None:
            if problem:
                self.status.set_text(problem)
            return
        problem = problem or self.scan_problem(run)
        if problem or cancelled:
            self.status.set_text(
                _("Read cancelled. Previous complete findings and marks remain.")
                if cancelled
                else problem
            )
            return
        self.v_r.publish_review(run)
        self.status.set_text(
            _(
                "Complete research review: %(records)d records; %(groups)d finding groups."
            )
            % {"records": run["processed"], "groups": len(run["parents"])}
        )

    def cb_saved_records(self, *args: Any) -> None:
        """Retire displayed record actions while retaining the full research findings."""
        self._revision += 1
        if self._closed or self._retired:
            return
        self.status.set_text(
            _(
                "Saved records or name display changed. Existing findings remain inspectable; Run again."
            )
        )
        if self.v_r is not None:
            self.v_r.result_changed()

    def cb_tree_changed(self, *args: Any) -> None:
        """Retire the original tree and clear private findings and staging."""
        self._retired = True
        if self._run is not None:
            self._run["cancelled"] = True
        if self.v_r is not None:
            self.v_r.retire_tree()
        self.top.get_object("button4").set_sensitive(False)
        if not self._in_batch:
            self.finish_scan()
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )

    def clean_up(self) -> None:
        """Release native read work and original-tree observers without a write."""
        self._closed = True
        self.finish_scan(cancelled=True)
        for source, key in self._handlers:
            source.disconnect(key)
        self._handlers.clear()
        self.add_results = None
        self.update = None
        self.v_r = None
        ManagedWindow.clean_up(self)

    def process_family(
        self,
        cli,
        verify_family,
        hwdif,
        yngmar,
        oldmar,
        oldmom,
        olddad,
        yngmom,
        yngdad,
        cbspan,
        cspace,
        estimate_age,
    ):
        """runs all family rules on the given family"""
        rule_list = [
            SameSexFamily(self.db, verify_family),
            FemaleHusband(self.db, verify_family),
            MaleWife(self.db, verify_family),
            SameSurnameFamily(self.db, verify_family),
            LargeAgeGapFamily(self.db, verify_family, hwdif, estimate_age),
            MarriageBeforeBirth(self.db, verify_family, estimate_age),
            MarriageAfterDeath(self.db, verify_family, estimate_age),
            EarlyMarriage(self.db, verify_family, yngmar, estimate_age),
            LateMarriage(self.db, verify_family, oldmar, estimate_age),
            OldParent(self.db, verify_family, oldmom, olddad, estimate_age),
            YoungParent(self.db, verify_family, yngmom, yngdad, estimate_age),
            UnbornParent(self.db, verify_family, estimate_age),
            DeadParent(self.db, verify_family, estimate_age),
            LargeChildrenSpan(self.db, verify_family, cbspan, estimate_age),
            LargeChildrenAgeDiff(self.db, verify_family, cspace, estimate_age),
            MarriedRelation(self.db, verify_family),
            ChildrenOrderIncorrect(self.db, verify_family, estimate_age),
            FamilyHasEventsOfTypeUnknown(self.db, verify_family),
            FamilyHasEventsInWrongOrder(self.db, verify_family),
        ]

        for rule in rule_list:
            if rule.broken():
                self.add_results(rule.report_itself())

        if not cli:
            self.update()

    def process_person(
        self,
        cli,
        verify_person,
        oldage,
        wedder,
        oldunm,
        mxchilddad,
        mxchildmom,
        invdate,
        estimate_age,
    ):
        """runs all person rules on the given person"""
        rule_list = [
            BirthAfterBapt(self.db, verify_person),
            DeathBeforeBapt(self.db, verify_person),
            BirthAfterBury(self.db, verify_person),
            DeathAfterBury(self.db, verify_person),
            BirthAfterDeath(self.db, verify_person),
            BaptAfterBury(self.db, verify_person),
            OldAge(self.db, verify_person, oldage, estimate_age),
            OldAgeButNoDeath(self.db, verify_person, oldage, estimate_age),
            UnknownGender(self.db, verify_person),
            MultipleParents(self.db, verify_person),
            MarriedOften(self.db, verify_person, wedder),
            OldUnmarried(self.db, verify_person, oldunm, estimate_age),
            TooManyChildren(self.db, verify_person, mxchilddad, mxchildmom),
            Disconnected(self.db, verify_person),
            InvalidBirthDate(self.db, verify_person, invdate),
            InvalidDeathDate(self.db, verify_person, invdate),
            BirthEqualsDeath(self.db, verify_person),
            BirthEqualsMarriage(self.db, verify_person),
            DeathEqualsMarriage(self.db, verify_person),
            BaptTooLate(self.db, verify_person),
            BuryTooLate(self.db, verify_person),
            FamilyOrderIncorrect(self.db, verify_person, estimate_age),
            PersonHasEventsOfTypeUnknown(self.db, verify_person),
            PersonHasEventsInWrongOrder(self.db, verify_person),
        ]
        for rule in rule_list:
            if rule.broken():
                self.add_results(rule.report_itself())

        if not cli:
            self.update()

    def scan_records(self, options: dict[str, Any]) -> Iterator[str]:
        """Yield between native cache and record reads without changing rule semantics."""
        clear_cache()
        try:
            if self.db.get_number_of_people() <= _person_cache_size:
                for person in self.db.iter_people():
                    _person_cache[ref(self.db), person.handle] = VerifyPerson(
                        self.db, person
                    )
                    yield "cache"
            if self.db.get_number_of_families() <= _family_cache_size:
                for family in self.db.iter_families():
                    _family_cache[ref(self.db), family.handle] = VerifyFamily(
                        self.db, family
                    )
                    yield "cache"
            family_handles = set(self.db.get_family_handles())
            family_args = [
                options[key]
                for key in (
                    "hwdif",
                    "yngmar",
                    "oldmar",
                    "oldmom",
                    "olddad",
                    "yngmom",
                    "yngdad",
                    "cbspan",
                    "cspace",
                    "estimate_age",
                )
            ]
            person_args = [
                options[key]
                for key in (
                    "oldage",
                    "wedder",
                    "oldunm",
                    "mxchilddad",
                    "mxchildmom",
                    "invdate",
                    "estimate_age",
                )
            ]
            for person in self.db.iter_people():
                verify_person = VerifyPerson(self.db, person)
                _person_cache[ref(self.db), verify_person.get_handle()] = verify_person
                for handle in verify_person.get_family_handle_list():
                    if handle in family_handles:
                        self.process_family(
                            True, find_family(self.db, handle), *family_args
                        )
                        family_handles.remove(handle)
                        yield "family"
                self.process_person(True, verify_person, *person_args)
                yield "person"
            for handle in family_handles:
                self.process_family(True, find_family(self.db, handle), *family_args)
                yield "family"
        finally:
            clear_cache()

    def run_the_tool(self, cli: bool = False) -> None:
        """Retain the native CLI report and synchronous callable entry point."""
        self.set_total(
            self.db.get_number_of_people() + self.db.get_number_of_families()
        )
        for stage in self.scan_records(dict(self.options.handler.options_dict)):
            if not cli and stage in ("person", "family"):
                self.update()


# -------------------------------------------------------------------------
#
# Display the results
#
# -------------------------------------------------------------------------
class VerifyResults(ManagedWindow):
    """GUI class to show the results in another dialog"""

    IGNORE_COL = 0
    WARNING_COL = 1
    OBJ_ID_COL = 2
    OBJ_NAME_COL = 3
    OBJ_TYPE_COL = 4
    RULE_ID_COL = 5
    OBJ_HANDLE_COL = 6
    FG_COLOR_COL = 7
    TRUE_COL = 8
    SHOW_COL = 9

    def __init__(self, dbstate, uistate, track, glade, closeall, owner):
        """initialize things"""
        self.title = _("Data Verification Results")

        ManagedWindow.__init__(self, uistate, track, self.__class__)

        self.dbstate = dbstate
        self.db = dbstate.db
        self.owner = owner
        self._closed = False
        self._retired = False
        self._reading = False
        self._parent_close = False
        self._result_revision: int | None = None
        self._staging: dict[str, Any] | None = None
        self._result_options: dict[str, Any] = {}
        self.ignores = {}
        self._mark_load_problem = False
        self._mark_digest: bytes | None = None
        self.closeall = closeall
        self._set_filename()
        self.top = glade
        window = self.top.get_object("verify_result")
        self.set_window(window, self.top.get_object("title2"), self.title)
        self.setup_configs("interface.verifyresults", 740, 580)
        window.connect("close", self.close)
        close_btn = self.top.get_object("closebutton1")
        close_btn.connect("clicked", self.close)

        self.warn_tree = self.top.get_object("warn_tree")
        self.warn_tree.connect("row-activated", self.cb_row_activated)

        self.selection = self.warn_tree.get_selection()

        self.hide_button = self.top.get_object("hide_button")
        self.hide_button.connect("toggled", self.hide_toggled)

        self.mark_button = self.top.get_object("mark_all")
        self.mark_button.connect("clicked", self.mark_clicked)

        self.unmark_button = self.top.get_object("unmark_all")
        self.unmark_button.connect("clicked", self.unmark_clicked)

        self.invert_button = self.top.get_object("invert_all")
        self.invert_button.connect("clicked", self.invert_clicked)

        self.parent_iter_cache = {}

        self.real_model = self.new_model()
        self.filt_model = self.real_model.filter_new()
        self.filt_model.set_visible_column(VerifyResults.TRUE_COL)
        if hasattr(self.filt_model, "sort_new_with_model"):
            self.sort_model = self.filt_model.sort_new_with_model()
        else:
            self.sort_model = Gtk.TreeModelSort.new_with_model(self.filt_model)
        self.warn_tree.set_model(self.sort_model)

        self.renderer = Gtk.CellRendererText()
        self.img_renderer = Gtk.CellRendererPixbuf()
        self.bool_renderer = Gtk.CellRendererToggle()
        self.bool_renderer.connect("toggled", self.selection_toggled)
        self.track_ref_for_deletion("bool_renderer")

        # Add ignore column
        ignore_column = Gtk.TreeViewColumn(
            _("Mark"), self.bool_renderer, active=VerifyResults.IGNORE_COL
        )
        ignore_column.set_sort_column_id(VerifyResults.IGNORE_COL)
        self.warn_tree.append_column(ignore_column)

        # Add image column
        img_column = Gtk.TreeViewColumn(None, self.img_renderer)
        img_column.set_cell_data_func(self.img_renderer, self.get_image)
        self.warn_tree.append_column(img_column)

        # Add column with the warning text
        warn_column = Gtk.TreeViewColumn(
            _("Warning"),
            self.renderer,
            text=VerifyResults.WARNING_COL,
            foreground=VerifyResults.FG_COLOR_COL,
        )
        warn_column.set_sort_column_id(VerifyResults.WARNING_COL)
        self.warn_tree.append_column(warn_column)

        # Add column with object gramps_id
        id_column = Gtk.TreeViewColumn(
            _("ID"),
            self.renderer,
            text=VerifyResults.OBJ_ID_COL,
            foreground=VerifyResults.FG_COLOR_COL,
        )
        id_column.set_sort_column_id(VerifyResults.OBJ_ID_COL)
        self.warn_tree.append_column(id_column)

        # Add column with object name
        name_column = Gtk.TreeViewColumn(
            _("Name"),
            self.renderer,
            text=VerifyResults.OBJ_NAME_COL,
            foreground=VerifyResults.FG_COLOR_COL,
        )
        name_column.set_sort_column_id(VerifyResults.OBJ_NAME_COL)
        self.warn_tree.append_column(name_column)

        self.build_finding_desk()
        self.selection.connect("changed", self.cb_selected_finding)
        self.show()
        self.window_shown = True
        self.update_actions()

    @staticmethod
    def new_model() -> Gtk.TreeStore:
        """Create a detached native finding model with the original columns."""
        return Gtk.TreeStore(bool, str, str, str, str, object, str, str, bool, bool)

    def build_finding_desk(self) -> None:
        """Expose a full selectable finding and exact native record actions."""
        content = self.top.get_object("title2").get_parent()
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "No complete research review yet. These rules identify possible issues; they do not establish genealogy conclusions or repair records."
            )
        )
        content.pack_start(self.status, False, False, 6)
        self.detail = Gtk.TextView()
        self.detail.set_editable(False)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD)
        self.detail.get_accessible().set_name(_("Full research finding"))
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(110)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.detail)
        content.pack_start(scroll, False, True, 0)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.show_record = Gtk.Button(label=_("Show record"))
        self.show_record.connect("clicked", self.cb_show_record)
        self.edit_record = Gtk.Button(label=_("Edit record"))
        self.edit_record.connect("clicked", self.cb_edit_record)
        self.save_marks = Gtk.Button(label=_("Save marks"))
        self.save_marks.connect("clicked", self.cb_save_marks)
        self.discard_marks = Gtk.Button(label=_("Close without saving marks"))
        self.discard_marks.connect("clicked", self.cb_close_without_saving)
        for button in (
            self.show_record,
            self.edit_record,
            self.save_marks,
            self.discard_marks,
        ):
            actions.pack_start(button, False, False, 0)
        content.pack_start(actions, False, False, 0)

    def result_current(self) -> bool:
        """Require the exact original saved-data revision before record actions."""
        return bool(
            not self._closed
            and not self._retired
            and self.owner.same_tree()
            and self._result_revision is not None
            and self._result_revision == self.owner._revision
        )

    def selected_row(self) -> Any:
        """Read the exact selected visible native row."""
        model, node = self.selection.get_selected()
        return model[node] if node is not None else None

    def update_actions(self) -> None:
        """Keep record actions distinct from local finding-mark operations."""
        row = self.selected_row()
        record = row is not None and row[self.OBJ_TYPE_COL] in (
            Rule.TYPE_PERSON,
            Rule.TYPE_FAMILY,
        )
        for button in (self.show_record, self.edit_record):
            button.set_sensitive(self.result_current() and record)
        marking = (
            not self._closed
            and not self._retired
            and not self._reading
            and self._result_revision is not None
        )
        for button in (
            self.mark_button,
            self.unmark_button,
            self.invert_button,
            self.save_marks,
        ):
            button.set_sensitive(marking)
        self.bool_renderer.set_property("sensitive", marking)

    def set_reading(self, reading: bool) -> None:
        """Retain the complete review while freezing its mark draft during a read."""
        if self._closed:
            return
        self._reading = reading
        self.update_actions()

    def finding_key(self, row: Any) -> tuple[Any, ...]:
        """Identify a finding by native object, exact handle, parameterised rule and message."""
        if row[self.OBJ_TYPE_COL] == Rule.TYPE_GROUP:
            child = self.real_model.iter_children(row.iter)
            message = (
                self.real_model[child][self.WARNING_COL]
                if child is not None
                else row[self.WARNING_COL]
            )
            return (Rule.TYPE_GROUP, message)
        return (
            row[self.OBJ_TYPE_COL],
            row[self.OBJ_HANDLE_COL],
            row[self.RULE_ID_COL],
            row[self.WARNING_COL],
        )

    def publish_review(self, run: dict[str, Any]) -> None:
        """Install one complete native finding set and retain surviving reading context."""
        row = self.selected_row()
        selected = self.finding_key(row) if row is not None else None
        expanded = set()
        for message, node in self.parent_iter_cache.items():
            real_path = self.real_model.get_path(node)
            filt_path = self.filt_model.convert_child_path_to_path(real_path)
            path = (
                self.sort_model.convert_child_path_to_path(filt_path)
                if filt_path is not None
                else None
            )
            if path is not None and self.warn_tree.row_expanded(path):
                expanded.add(message)
        sort_id, order = self.sort_model.get_sort_column_id()
        self.real_model = run["model"]
        self.parent_iter_cache = run["parents"]
        self._result_revision = run["revision"]
        self._result_options = dict(run["options"])
        self.ignores = run["marks"]
        self.filt_model = self.real_model.filter_new()
        self.filt_model.set_visible_column(
            self.SHOW_COL if self.hide_button.get_active() else self.TRUE_COL
        )
        self.sort_model = Gtk.TreeModelSort.new_with_model(self.filt_model)
        self.sort_model.set_sort_column_id(
            (
                sort_id
                if sort_id is not None
                else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
            ),
            order,
        )
        self.refresh_all_parent_texts()
        self.warn_tree.set_model(self.sort_model)
        selected_path = None
        for message, node in self.parent_iter_cache.items():
            real_path = self.real_model.get_path(node)
            filt_path = self.filt_model.convert_child_path_to_path(real_path)
            path = (
                self.sort_model.convert_child_path_to_path(filt_path)
                if filt_path is not None
                else None
            )
            if path is not None and message in expanded:
                self.warn_tree.expand_row(path, False)
            child = self.real_model.iter_children(node)
            while child is not None:
                leaf = self.real_model[child]
                if selected == self.finding_key(leaf):
                    filt_path = self.filt_model.convert_child_path_to_path(
                        self.real_model.get_path(child)
                    )
                    selected_path = (
                        self.sort_model.convert_child_path_to_path(filt_path)
                        if filt_path is not None
                        else None
                    )
                    break
                child = self.real_model.iter_next(child)
            if selected == (Rule.TYPE_GROUP, message):
                selected_path = path
        if selected_path is not None:
            self.warn_tree.expand_to_path(selected_path)
            self.selection.select_path(selected_path)
            self.warn_tree.scroll_to_cell(selected_path, None, False, 0, 0)
        self.status.set_text(
            _(
                "Complete research review of saved-record revision %(revision)d. %(groups)d finding groups; original thresholds and heuristic rules apply."
            )
            % {"revision": run["revision"], "groups": len(run["parents"])}
        )
        if self._mark_load_problem:
            self.status.set_text(
                self.status.get_text()
                + " "
                + _(
                    "The previous mark file could not be read and will not be overwritten. Current marks remain an in-session draft."
                )
            )
        self.cb_selected_finding(self.selection)
        self.update_actions()

    def cb_selected_finding(self, selection: Gtk.TreeSelection) -> None:
        """Display full literal finding values and the captured option context."""
        row = self.selected_row()
        text = ""
        if row is not None:
            if row[self.OBJ_TYPE_COL] == Rule.TYPE_GROUP:
                text = row[self.WARNING_COL]
            else:
                text = _(
                    "%(message)s\n\n%(type)s: %(name)s [%(id)s]\nRule: %(rule)s\nSaved-record revision: %(revision)s"
                ) % {
                    "message": row[self.WARNING_COL],
                    "type": row[self.OBJ_TYPE_COL],
                    "name": row[self.OBJ_NAME_COL],
                    "id": row[self.OBJ_ID_COL],
                    "rule": str(row[self.RULE_ID_COL]),
                    "revision": self._result_revision,
                }
            if self._result_options:
                text += (
                    "\n\n"
                    + _("Captured native option values")
                    + "\n"
                    + "\n".join(
                        "%s = %s" % (key, value)
                        for key, value in self._result_options.items()
                    )
                )
            if not self.result_current():
                text += "\n\n" + _(
                    "Retained finding: saved records or name display changed. Run again before opening a record from this review."
                )
        self.detail.get_buffer().set_text(text)
        self.update_actions()

    def result_changed(self) -> None:
        """Retain findings and marks while retiring saved-record navigation."""
        if self._closed:
            return
        self.status.set_text(
            _(
                "Saved records or name display changed. Findings remain inspectable; Run again before Show or Edit."
            )
        )
        self.cb_selected_finding(self.selection)

    def retire_tree(self) -> None:
        """Erase original-tree private findings and retire all record and mark actions."""
        if self._closed:
            return
        self._retired = True
        self._result_revision = None
        self._staging = None
        self._result_options.clear()
        self.real_model.clear()
        self.parent_iter_cache.clear()
        self.ignores.clear()
        self.detail.get_buffer().set_text("")
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )
        self.update_actions()

    def open_row(self, row: Any, edit: bool) -> None:
        """Resolve the exact finding handle in its original current revision."""
        if not self.result_current() or row is None:
            self.result_changed()
            return
        category = row[self.OBJ_TYPE_COL]
        handle = row[self.OBJ_HANDLE_COL]
        editor: type[EditPerson] | type[EditFamily]
        try:
            if category == Rule.TYPE_PERSON:
                record = self.db.get_person_from_handle(handle)
                editor, nav_type = EditPerson, "Person"
            elif category == Rule.TYPE_FAMILY:
                record = self.db.get_family_from_handle(handle)
                editor, nav_type = EditFamily, "Family"
            else:
                return
            if record is None:
                self.status.set_text(
                    _("This exact record is no longer available. Run again.")
                )
                return
            if edit:
                editor(self.dbstate, self.uistate, self.track, record)
            else:
                self.uistate.set_active(handle, nav_type)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open a native verification finding record")
            self.status.set_text(
                _(
                    "The exact record could not be opened. The finding remains inspectable."
                )
            )

    def cb_show_record(self, button: Gtk.Button) -> None:
        """Navigate to the exact selected Person or Family."""
        self.open_row(self.selected_row(), False)

    def cb_edit_record(self, button: Gtk.Button) -> None:
        """Open the native editor for the exact selected Person or Family."""
        self.open_row(self.selected_row(), True)

    def cb_row_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Activate the clicked or keyboard row rather than an unrelated selection."""
        if tree.get_model() is not self.sort_model:
            return
        row = self.sort_model[path]
        if row[self.OBJ_TYPE_COL] == Rule.TYPE_GROUP:
            if tree.row_expanded(path):
                tree.collapse_row(path)
            else:
                tree.expand_row(path, False)
        else:
            self.open_row(row, True)

    def cb_save_marks(self, button: Gtk.Button) -> None:
        """Save the current leaf marks without closing either native window."""
        if (
            self._closed
            or self._retired
            or self._reading
            or self._result_revision is None
        ):
            return
        if self.save_ignored(self.get_new_marking()):
            self.status.set_text(_("Finding marks were saved for this original tree."))
        else:
            self.status.set_text(
                _(
                    "Finding marks could not be saved. The previous file and current draft remain; select Save marks to retry."
                )
            )

    def cb_close_without_saving(self, button: Gtk.Button) -> None:
        """Explicitly discard the in-session mark draft while preserving the saved file."""
        self._parent_close = True
        self.close()

    def clean_up(self) -> None:
        """Release private finding snapshots and read-only model references."""
        self._closed = True
        self._staging = None
        self._result_options.clear()
        self.real_model.clear()
        self.parent_iter_cache.clear()
        self.ignores.clear()
        self.detail.get_buffer().set_text("")
        ManagedWindow.clean_up(self)

    def _set_filename(self):
        """set the file where people who will be ignored will be kept"""
        db_filename = self.db.get_save_path()
        if isinstance(db_filename, str):
            db_filename = db_filename.encode("utf-8")
        md5sum = md5(db_filename, usedforsecurity=False)
        self.ignores_filename = os.path.join(
            USER_DATA_VERSION, md5sum.hexdigest() + os.path.extsep + "vfm"
        )

    def load_ignored(self, db_filename: str) -> None:
        """get ready to load the file with the previously-ignored people"""
        ## a new Gramps major version means recreating the .vfm file.
        ## User can copy over old one, with name of new one, but no guarantee
        ## that will work.
        if not self._load_ignored(self.ignores_filename):
            self.ignores = {}

    @staticmethod
    def _mark_contents(filename: str) -> bytes | None:
        """Read only an ordinary local mark file, never a redirected target."""
        path = Path(filename)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise OSError(_("The verification marks are not a regular file."))
        return path.read_bytes()

    def _load_ignored(self, filename: str) -> bool:
        """Accept legacy mark sets without resolving arbitrary stored classes."""
        self._mark_digest = None
        self._mark_load_problem = False
        try:
            payload = self._mark_contents(filename)
            if payload is None:
                return False
            marks = read_legacy_value(payload)
            if not isinstance(marks, dict) or any(
                not isinstance(handle, str)
                or not isinstance(rules, (set, frozenset, list, tuple))
                for handle, rules in marks.items()
            ):
                raise ValueError(_("Invalid verification mark file."))
            self.ignores = {handle: set(rules) for handle, rules in marks.items()}
            self._mark_digest = sha256(payload).digest()
            return True
        except (OSError, EOFError, pickle.PickleError, TypeError, ValueError):
            self._mark_load_problem = True
            LOG.warning("Could not read original native verification marks")
            return False

    def save_ignored(self, new_ignores: dict[str, set[Any]]) -> bool:
        """Replace the original-tree mark file only after a complete atomic write."""
        if self._mark_load_problem:
            return False
        if self._save_ignored(self.ignores_filename, new_ignores):
            self.ignores = new_ignores
            return True
        return False

    def _save_ignored(self, filename: str, marks: dict[str, set[Any]]) -> bool:
        """Retain the legacy pickle format and previous file on a failed replacement."""
        temporary = None
        try:
            payload = pickle.dumps(marks, 1)
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=os.path.dirname(filename), prefix=".vfm-", delete=False
            ) as stream:
                temporary = stream.name
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            current = self._mark_contents(filename)
            digest = sha256(current).digest() if current is not None else None
            if digest != self._mark_digest:
                LOG.warning("Verification marks changed in another window")
                return False
            if current is not None:
                os.chmod(temporary, os.stat(filename).st_mode & 0o777)
                os.replace(temporary, filename)
            elif os.name == "nt":
                os.rename(temporary, filename)
            else:
                os.link(temporary, filename)
            self._mark_digest = sha256(payload).digest()
            return True
        except (OSError, pickle.PickleError, TypeError, ValueError):
            LOG.warning("Could not replace native verification marks")
            return False
        finally:
            if temporary is not None and os.path.exists(temporary):
                try:
                    os.unlink(temporary)
                except OSError:
                    LOG.warning(
                        "Could not remove an incomplete native verification mark file"
                    )

    def get_marking(self, handle, rule_id):
        if handle in self.ignores:
            return rule_id in self.ignores[handle]
        return False

    def get_new_marking(self) -> dict[str, set[Any]]:
        """Collect leaf marks using the original handle and parameterised rule identity."""
        new_ignores: dict[str, set[Any]] = {}
        parent = self.real_model.get_iter_first()
        while parent is not None:
            child = self.real_model.iter_children(parent)
            while child is not None:
                row = self.real_model[child]
                if row[self.IGNORE_COL] and row[self.OBJ_HANDLE_COL]:
                    new_ignores.setdefault(row[self.OBJ_HANDLE_COL], set()).add(
                        row[self.RULE_ID_COL]
                    )
                child = self.real_model.iter_next(child)
            parent = self.real_model.iter_next(parent)
        return new_ignores

    def close(self, *obj: Any) -> None:
        """Keep a failed mark-save draft open for explicit recovery."""
        if self._closed:
            return
        if (
            not self._retired
            and not self._parent_close
            and self._result_revision is not None
        ):
            if not self.save_ignored(self.get_new_marking()):
                self.status.set_text(
                    _(
                        "Marks could not be saved. Both windows remain open and the previous file is unchanged; select Save marks to retry."
                    )
                )
                return
        closeall = self.closeall
        parent_open = self.owner.opened
        ManagedWindow.close(self, *obj)
        if parent_open:
            closeall()

    def set_parent_text(self, parent_iter, msg, num):
        """update the parent rows message including the number of the children"""
        parent_msg = msg + " (" + str(num) + ")"
        self.real_model.set_value(parent_iter, VerifyResults.WARNING_COL, parent_msg)

    def refresh_all_parent_texts(self):
        """sync all parent texts with the number of currently displayed children"""
        parent_iter = self.filt_model.get_iter_first()
        while parent_iter:
            child_iter = self.filt_model.iter_children(parent_iter)
            if child_iter:
                msg = self.filt_model.get_value(child_iter, VerifyResults.WARNING_COL)
                num = self.filt_model.iter_n_children(parent_iter)
                real_parent_iter = self.filt_model.convert_iter_to_child_iter(
                    parent_iter
                )
                self.set_parent_text(real_parent_iter, msg, num)
            parent_iter = self.filt_model.iter_next(parent_iter)

    def hide_toggled(self, button: Gtk.ToggleButton) -> None:
        """Retain sort, expanded groups and surviving exact selection when filtering marks."""
        row = self.selected_row()
        real_selected = None
        if row is not None:
            sort_path = self.sort_model.get_path(row.iter)
            filt_path = self.sort_model.convert_path_to_child_path(sort_path)
            real_selected = self.filt_model.convert_path_to_child_path(filt_path)
        expanded = []
        parent = self.sort_model.get_iter_first()
        while parent is not None:
            path = self.sort_model.get_path(parent)
            if self.warn_tree.row_expanded(path):
                filt_path = self.sort_model.convert_path_to_child_path(path)
                expanded.append(self.filt_model.convert_path_to_child_path(filt_path))
            parent = self.sort_model.iter_next(parent)
        sort_id, order = self.sort_model.get_sort_column_id()
        self.filt_model = self.real_model.filter_new()
        if button.get_active():
            button.set_label(_("_Show all"))
            self.filt_model.set_visible_column(self.SHOW_COL)
        else:
            button.set_label(_("_Hide marked"))
            self.filt_model.set_visible_column(self.TRUE_COL)
        self.sort_model = Gtk.TreeModelSort.new_with_model(self.filt_model)
        self.refresh_all_parent_texts()
        self.sort_model.set_sort_column_id(
            (
                sort_id
                if sort_id is not None
                else Gtk.TREE_SORTABLE_UNSORTED_SORT_COLUMN_ID
            ),
            order,
        )
        self.warn_tree.set_model(self.sort_model)
        for real_path in expanded:
            filt_path = self.filt_model.convert_child_path_to_path(real_path)
            path = (
                self.sort_model.convert_child_path_to_path(filt_path)
                if filt_path is not None
                else None
            )
            if path is not None:
                self.warn_tree.expand_row(path, False)
        if real_selected is not None:
            filt_path = self.filt_model.convert_child_path_to_path(real_selected)
            path = (
                self.sort_model.convert_child_path_to_path(filt_path)
                if filt_path is not None
                else None
            )
            if path is not None:
                self.warn_tree.expand_to_path(path)
                self.selection.select_path(path)
        self.cb_selected_finding(self.selection)

    def set_row_selection(self, row_iter, value):
        """toggle the given rows checkbox"""
        path = self.real_model.get_path(row_iter)
        self.real_model.set_value(row_iter, VerifyResults.IGNORE_COL, value)
        self.real_model.set_value(row_iter, VerifyResults.SHOW_COL, not value)
        self.real_model.row_changed(path, row_iter)

    def selection_toggled(self, cell, path_string):
        """the rows checkbox click handler"""
        if self._reading or self._retired or self._closed:
            return
        sort_path = tuple(map(int, path_string.split(":")))
        filt_path = self.sort_model.convert_path_to_child_path(Gtk.TreePath(sort_path))
        real_path = self.filt_model.convert_path_to_child_path(filt_path)
        row = self.real_model[real_path]
        the_type = row[VerifyResults.OBJ_TYPE_COL]

        ignore = not row[VerifyResults.IGNORE_COL]
        if the_type == Rule.TYPE_GROUP:
            # (un)select all children when the parent gets activly (un)selected
            child_iter = self.real_model.iter_children(row.iter)
            while child_iter:
                self.set_row_selection(child_iter, ignore)
                child_iter = self.real_model.iter_next(child_iter)
        else:
            parent_iter = self.real_model.iter_parent(row.iter)
            parent_ignore = self.real_model.get_value(
                parent_iter, VerifyResults.IGNORE_COL
            )
            if parent_ignore and not ignore:
                # remove the parents selection when a child becomes no longer selected
                self.set_row_selection(parent_iter, False)
            else:
                all_ignored = True
                child_iter = self.real_model.iter_children(parent_iter)
                while child_iter:
                    # check if all children are selected (or not)
                    if self.real_model.get_path(child_iter) == real_path:
                        # the value of the triggering row is not yet synced into
                        #   the model so we can't read it from there
                        value = ignore
                    else:
                        value = self.real_model.get_value(
                            child_iter, VerifyResults.IGNORE_COL
                        )
                    if not value:
                        all_ignored = False
                        break
                    child_iter = self.real_model.iter_next(child_iter)
                if all_ignored:
                    # select parent when all children become selected
                    self.set_row_selection(parent_iter, True)
                elif self.hide_button.get_active():
                    # update parents warning text when view is in filter mode
                    filt_iter = self.filt_model.get_iter(filt_path)
                    filt_parent_iter = self.filt_model.iter_parent(filt_iter)
                    num_children = self.filt_model.iter_n_children(filt_parent_iter)
                    msg = row[VerifyResults.WARNING_COL]
                    self.set_parent_text(parent_iter, msg, num_children - 1)
        self.set_row_selection(row.iter, ignore)

    def mark_unmark(self, mark):
        """either selects or unselects all rows"""
        parent_iter = self.real_model.get_iter_first()
        while parent_iter:
            ignore = self.real_model.get_value(parent_iter, VerifyResults.IGNORE_COL)
            if (mark and not ignore) or not mark:
                # if the parent should be selected but is already selected skip it
                # if the selection should be removed we must always loop through
                #   all children
                child_iter = self.real_model.iter_children(parent_iter)
                while child_iter:
                    self.set_row_selection(child_iter, mark)
                    child_iter = self.real_model.iter_next(child_iter)
                self.set_row_selection(parent_iter, mark)
            parent_iter = self.real_model.iter_next(parent_iter)
        self.filt_model.refilter()
        self.refresh_all_parent_texts()

    def mark_clicked(self, mark_button):
        """the mark button click handler"""
        self.mark_unmark(True)

    def unmark_clicked(self, unmark_button):
        """the unmark button click handler"""
        self.mark_unmark(False)

    def invert_clicked(self, invert_button):
        """invert the current selection"""
        parent_iter = self.real_model.get_iter_first()
        while parent_iter:
            child_iter = self.real_model.iter_children(parent_iter)
            all_ignored = True
            while child_iter:
                ignore = not self.real_model.get_value(
                    child_iter, VerifyResults.IGNORE_COL
                )
                if not ignore:
                    all_ignored = False
                self.set_row_selection(child_iter, ignore)
                child_iter = self.real_model.iter_next(child_iter)
            self.set_row_selection(parent_iter, all_ignored)
            parent_iter = self.real_model.iter_next(parent_iter)
        self.filt_model.refilter()
        self.refresh_all_parent_texts()

    def get_image(self, column, cell, model, iter_, user_data=None):
        """flag whether each line is a person or family"""
        the_type = model.get_value(iter_, VerifyResults.OBJ_TYPE_COL)
        if the_type == Rule.TYPE_PERSON:
            cell.set_property("icon-name", "gramps-person")
        elif the_type == Rule.TYPE_FAMILY:
            cell.set_property("icon-name", "gramps-family")
        else:
            cell.set_property("icon-name", None)

    def add_results(self, results: tuple[Any, ...]) -> None:
        """Append a native finding only to its detached complete-review candidate."""
        run = self._staging
        if run is None:
            return
        msg, gramps_id, name, the_type, rule_id, severity, handle = results
        ignore = rule_id in run["marks"].get(handle, set())
        color = "red" if severity == Rule.ERROR else None
        model = run["model"]
        parents = run["parents"]
        if msg not in parents:
            parents[msg] = model.append(
                None,
                [
                    True,
                    msg,
                    None,
                    None,
                    Rule.TYPE_GROUP,
                    rule_id,
                    None,
                    color,
                    True,
                    False,
                ],
            )
        parent = parents[msg]
        model.append(
            parent,
            [
                ignore,
                msg,
                gramps_id,
                name,
                the_type,
                rule_id,
                handle,
                color,
                True,
                not ignore,
            ],
        )
        all_marked = model.get_value(parent, self.IGNORE_COL) and ignore
        model.set_value(parent, self.IGNORE_COL, all_marked)
        model.set_value(parent, self.SHOW_COL, not all_marked)
        model.set_value(
            parent, self.WARNING_COL, msg + " (%d)" % model.iter_n_children(parent)
        )

    def build_menu_names(self, obj):
        """build the menu names"""
        return (self.title, self.title)


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class VerifyOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        """initialize the options"""
        tool.ToolOptions.__init__(self, name, person_id)

        # Options specific for this report
        self.options_dict = {
            "oldage": 90,
            "hwdif": 30,
            "cspace": 8,
            "cbspan": 25,
            "yngmar": 17,
            "oldmar": 50,
            "oldmom": 48,
            "yngmom": 17,
            "yngdad": 18,
            "olddad": 65,
            "wedder": 3,
            "mxchildmom": 12,
            "mxchilddad": 15,
            "lngwdw": 30,
            "oldunm": 99,
            "estimate_age": 0,
            "invdate": 1,
        }
        # TODO these strings are defined in the glade file (more or less, since
        # those have accelerators), and so are not translated here, but that
        # means that a CLI user who runs gramps in a non-English language and
        # says (for instance) "show=oldage" will see "Maximum age" in English
        # (but I think such a CLI use is very unlikely and so is low priority,
        # especially since the tool's normal CLI output will be translated)
        self.options_help = {
            "oldage": ("=num", "Maximum age", "Age in years"),
            "hwdif": (
                "=num",
                "Maximum husband-wife age difference",
                "Age difference in years",
            ),
            "cspace": (
                "=num",
                "Maximum number of years between children",
                "Number of years",
            ),
            "cbspan": (
                "=num",
                "Maximum span of years for all children",
                "Span in years",
            ),
            "yngmar": ("=num", "Minimum age to marry", "Age in years"),
            "oldmar": ("=num", "Maximum age to marry", "Age in years"),
            "oldmom": ("=num", "Maximum age to bear a child", "Age in years"),
            "yngmom": ("=num", "Minimum age to bear a child", "Age in years"),
            "yngdad": ("=num", "Minimum age to father a child", "Age in years"),
            "olddad": ("=num", "Maximum age to father a child", "Age in years"),
            "wedder": (
                "=num",
                "Maximum number of spouses for a person",
                "Number of spouses",
            ),
            "mxchildmom": (
                "=num",
                "Maximum number of children for a woman",
                "Number of children",
            ),
            "mxchilddad": (
                "=num",
                "Maximum  number of children for a man",
                "Number of chidlren",
            ),
            "lngwdw": (
                "=num",
                "Maximum number of consecutive years "
                "of widowhood before next marriage",
                "Number of years",
            ),
            "oldunm": ("=num", "Maximum age for an unmarried person" "Number of years"),
            "estimate_age": (
                "=0/1",
                "Whether to estimate missing or inexact dates",
                ["Do not estimate", "Estimate dates"],
                True,
            ),
            "invdate": (
                "=0/1",
                "Whether to check for invalid dates" "Do not identify invalid dates",
                "Identify invalid dates",
                True,
            ),
        }


# -------------------------------------------------------------------------
#
# Base classes for different tests -- the rules
#
# -------------------------------------------------------------------------
class Rule:
    """
    Basic class for use in this tool.

    Other rules must inherit from this.
    """

    ID = 0
    TYPE = ""

    ERROR = 1
    WARNING = 2

    SEVERITY = WARNING

    TYPE_PERSON = "Person"
    TYPE_FAMILY = "Family"
    TYPE_GROUP = "Group"

    def __init__(self, db, obj):
        """initialize the rule"""
        self.db = db
        self.obj = obj

    def broken(self):
        """
        Return boolean indicating whether this rule is violated.
        """
        return False

    def get_message(self):
        """return the rule's error message"""
        assert False, "Need to be overriden in the derived class"

    def get_name(self):
        """return the persons or families primary name"""
        return self.obj.get_name()

    def get_handle(self):
        """return the object's handle"""
        return self.obj.get_handle()

    def get_id(self):
        """return the object's gramps_id"""
        return self.obj.gramps_id

    def get_rule_id(self):
        """return the rule's identification number, and parameters"""
        params = self._get_params()
        return (self.ID, params)

    def _get_params(self):
        """return the rule's parameters"""
        return tuple()

    def report_itself(self):
        """return the details about a rule"""
        handle = self.get_handle()
        the_type = self.TYPE
        rule_id = self.get_rule_id()
        severity = self.SEVERITY
        name = self.get_name()
        gramps_id = self.get_id()
        msg = self.get_message()
        self.get_message = None  # Needed for garbage collection
        return (msg, gramps_id, name, the_type, rule_id, severity, handle)


class PersonRule(Rule):
    """
    Person-based class.
    """

    TYPE = Rule.TYPE_PERSON


class FamilyRule(Rule):
    """
    Family-based class.
    """

    TYPE = Rule.TYPE_FAMILY


# -------------------------------------------------------------------------
#
# Actual rules for testing
#
# -------------------------------------------------------------------------
class BirthAfterBapt(PersonRule):
    """test if a person was baptised before their birth"""

    ID = 1
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date()
        bapt_date = self.obj.get_bapt_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        bapt_ok = bapt_date > 0 if bapt_date is not None else False
        return birth_ok and bapt_ok and birth_date > bapt_date

    def get_message(self):
        """return the rule's error message"""
        return _("Baptism before birth")


class DeathBeforeBapt(PersonRule):
    """test if a person died before their baptism"""

    ID = 2
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        death_date = self.obj.get_death_date()
        bapt_date = self.obj.get_bapt_date()
        bapt_ok = bapt_date > 0 if bapt_date is not None else False
        death_ok = death_date > 0 if death_date is not None else False
        return death_ok and bapt_ok and bapt_date > death_date

    def get_message(self):
        """return the rule's error message"""
        return _("Death before baptism")


class BirthAfterBury(PersonRule):
    """test if a person was buried before their birth"""

    ID = 3
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date()
        bury_date = self.obj.get_bury_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        bury_ok = bury_date > 0 if bury_date is not None else False
        return birth_ok and bury_ok and birth_date > bury_date

    def get_message(self):
        """return the rule's error message"""
        return _("Burial before birth")


class DeathAfterBury(PersonRule):
    """test if a person was buried before their death"""

    ID = 4
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        death_date = self.obj.get_death_date()
        bury_date = self.obj.get_bury_date()
        death_ok = death_date > 0 if death_date is not None else False
        bury_ok = bury_date > 0 if bury_date is not None else False
        return death_ok and bury_ok and death_date > bury_date

    def get_message(self):
        """return the rule's error message"""
        return _("Burial before death")


class BirthAfterDeath(PersonRule):
    """test if a person died before their birth"""

    ID = 5
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date()
        death_date = self.obj.get_death_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        death_ok = death_date > 0 if death_date is not None else False
        return birth_ok and death_ok and birth_date > death_date

    def get_message(self):
        """return the rule's error message"""
        return _("Death before birth")


class BaptAfterBury(PersonRule):
    """test if a person was buried before their baptism"""

    ID = 6
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        bapt_date = self.obj.get_bapt_date()
        bury_date = self.obj.get_bury_date()
        bapt_ok = bapt_date > 0 if bapt_date is not None else False
        bury_ok = bury_date > 0 if bury_date is not None else False
        return bapt_ok and bury_ok and bapt_date > bury_date

    def get_message(self):
        """return the rule's error message"""
        return _("Burial before baptism")


class OldAge(PersonRule):
    """test if a person died beyond the age the user has set"""

    ID = 7
    SEVERITY = Rule.WARNING

    def __init__(self, db, person, old_age, est):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self.old_age = old_age
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.old_age, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        age_at_death = get_age_at_death(self.obj, self.est)
        return age_at_death / 365 > self.old_age

    def get_message(self):
        """return the rule's error message"""
        return _("Old age at death")


class UnknownGender(PersonRule):
    """test if a person is neither a male nor a female"""

    ID = 8
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        return self.obj.get_gender() == Person.UNKNOWN

    def get_message(self):
        """return the rule's error message"""
        return _("Unknown gender")


class MultipleParents(PersonRule):
    """test if a person belongs to multiple families"""

    ID = 9
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        n_parent_sets = len(self.obj.get_parent_family_handle_list())
        return n_parent_sets > 1

    def get_message(self):
        """return the rule's error message"""
        return _("Multiple parents")


class MarriedOften(PersonRule):
    """test if a person was married 'often'"""

    ID = 10
    SEVERITY = Rule.WARNING

    def __init__(self, db, person, wedder):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self.wedder = wedder

    def _get_params(self):
        """return the rule's parameters"""
        return (self.wedder,)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        n_spouses = len(self.obj.get_family_handle_list())
        return n_spouses > self.wedder

    def get_message(self):
        """return the rule's error message"""
        return _("Married often")


class OldUnmarried(PersonRule):
    """test if a person was married when they died"""

    ID = 11
    SEVERITY = Rule.WARNING

    def __init__(self, db, person, old_unm, est):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self.old_unm = old_unm
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.old_unm, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        age_at_death = get_age_at_death(self.obj, self.est)
        n_spouses = len(self.obj.get_family_handle_list())
        return age_at_death / 365 > self.old_unm and n_spouses == 0

    def get_message(self):
        """return the rule's error message"""
        return _("Old and unmarried")


class TooManyChildren(PersonRule):
    """test if a person had 'too many' children"""

    ID = 12
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, mx_child_dad, mx_child_mom):
        """initialize the rule"""
        PersonRule.__init__(self, db, obj)
        self.mx_child_dad = mx_child_dad
        self.mx_child_mom = mx_child_mom

    def _get_params(self):
        """return the rule's parameters"""
        return (self.mx_child_dad, self.mx_child_mom)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        n_child = get_n_children(self.db, self.obj)

        if self.obj.get_gender == Person.MALE and n_child > self.mx_child_dad:
            return True

        if self.obj.get_gender == Person.FEMALE and n_child > self.mx_child_mom:
            return True

        return False

    def get_message(self):
        """return the rule's error message"""
        return _("Too many children")


class SameSexFamily(FamilyRule):
    """test if a family's parents are both male or both female"""

    ID = 13
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        same_sex = mother and father and (mother.get_gender() == father.get_gender())
        unknown_sex = mother and (mother.get_gender() == Person.UNKNOWN)
        return same_sex and not unknown_sex

    def get_message(self):
        """return the rule's error message"""
        return _("Same sex marriage")


class FemaleHusband(FamilyRule):
    """test if a family's 'husband' is female"""

    ID = 14
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        father = get_father(self.db, self.obj)
        return father and (father.get_gender() == Person.FEMALE)

    def get_message(self):
        """return the rule's error message"""
        return _("Female husband")


class MaleWife(FamilyRule):
    """test if a family's 'wife' is male"""

    ID = 15
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        return mother and (mother.get_gender() == Person.MALE)

    def get_message(self):
        """return the rule's error message"""
        return _("Male wife")


class SameSurnameFamily(FamilyRule):
    """test if a family's parents were born with the same surname"""

    ID = 16
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        _broken = False

        # Make sure both mother and father exist.
        if mother and father:
            mname = mother.get_surname()
            fname = father.get_surname()
            # Only compare birth names (not married names).
            if (
                mother.get_name_type() == NameType.BIRTH
                and father.get_name_type() == NameType.BIRTH
            ):
                # Empty names don't count.
                if len(mname) != 0 and len(fname) != 0:
                    # Finally, check if the names are the same.
                    if mname == fname:
                        _broken = True

        return _broken

    def get_message(self):
        """return the rule's error message"""
        return _("Husband and wife with the same surname")


class LargeAgeGapFamily(FamilyRule):
    """test if a family's parents were born far apart"""

    ID = 17
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, hw_diff, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.hw_diff = hw_diff
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.hw_diff, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0
        large_diff = abs(father_birth_date - mother_birth_date) / 365 > self.hw_diff
        return mother_birth_date_ok and father_birth_date_ok and large_diff

    def get_message(self):
        """return the rule's error message"""
        return _("Large age difference between spouses")


class MarriageBeforeBirth(FamilyRule):
    """test if each family's parent was born before the marriage"""

    ID = 18
    SEVERITY = Rule.ERROR

    def __init__(self, db, obj, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        marr_date = self.obj.get_marriage_date()
        marr_date_ok = marr_date > 0

        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        father_broken = (
            father_birth_date_ok and marr_date_ok and (father_birth_date > marr_date)
        )
        mother_broken = (
            mother_birth_date_ok and marr_date_ok and (mother_birth_date > marr_date)
        )

        return father_broken or mother_broken

    def get_message(self):
        """return the rule's error message"""
        return _("Marriage before birth")


class MarriageAfterDeath(FamilyRule):
    """test if each family's parent died before the marriage"""

    ID = 19
    SEVERITY = Rule.ERROR

    def __init__(self, db, obj, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        marr_date = self.obj.get_marriage_date()
        marr_date_ok = marr_date > 0

        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_death_date = mother.get_death_date(self.est)
        father_death_date = father.get_death_date(self.est)
        mother_death_date_ok = mother_death_date > 0
        father_death_date_ok = father_death_date > 0

        father_broken = (
            father_death_date_ok and marr_date_ok and (father_death_date < marr_date)
        )
        mother_broken = (
            mother_death_date_ok and marr_date_ok and (mother_death_date < marr_date)
        )

        return father_broken or mother_broken

    def get_message(self):
        """return the rule's error message"""
        return _("Marriage after death")


class EarlyMarriage(FamilyRule):
    """test if each family's parent was 'too young' at the marriage"""

    ID = 20
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, yng_mar, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.yng_mar = yng_mar
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (
            self.yng_mar,
            self.est,
        )

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        marr_date = self.obj.get_marriage_date()
        marr_date_ok = marr_date > 0

        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        father_broken = (
            father_birth_date_ok
            and marr_date_ok
            and father_birth_date < marr_date
            and ((marr_date - father_birth_date) / 365 < self.yng_mar)
        )
        mother_broken = (
            mother_birth_date_ok
            and marr_date_ok
            and mother_birth_date < marr_date
            and ((marr_date - mother_birth_date) / 365 < self.yng_mar)
        )

        return father_broken or mother_broken

    def get_message(self):
        """return the rule's error message"""
        return _("Early marriage")


class LateMarriage(FamilyRule):
    """test if each family's parent was 'too old' at the marriage"""

    ID = 21
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, old_mar, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.old_mar = old_mar
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.old_mar, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        marr_date = self.obj.get_marriage_date()
        marr_date_ok = marr_date > 0

        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        father_broken = (
            father_birth_date_ok
            and marr_date_ok
            and ((marr_date - father_birth_date) / 365 > self.old_mar)
        )
        mother_broken = (
            mother_birth_date_ok
            and marr_date_ok
            and ((marr_date - mother_birth_date) / 365 > self.old_mar)
        )

        return father_broken or mother_broken

    def get_message(self):
        """return the rule's error message"""
        return _("Late marriage")


class OldParent(FamilyRule):
    """test if each family's parent was 'too old' at a child's birth"""

    ID = 22
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, old_mom, old_dad, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.old_mom = old_mom
        self.old_dad = old_dad
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.old_mom, self.old_dad, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        for child_ref in self.obj.get_child_ref_list():
            child = find_person(self.db, child_ref.ref)
            child_birth_date = child.get_birth_date(self.est)
            child_birth_date_ok = child_birth_date > 0
            if not child_birth_date_ok:
                continue
            father_broken = father_birth_date_ok and (
                (child_birth_date - father_birth_date) / 365 > self.old_dad
            )
            if father_broken:
                self.get_message = self.father_message
                return True

            mother_broken = mother_birth_date_ok and (
                (child_birth_date - mother_birth_date) / 365 > self.old_mom
            )
            if mother_broken:
                self.get_message = self.mother_message
                return True
        return False

    def father_message(self):
        """return the rule's error message"""
        return _("Old father")

    def mother_message(self):
        """return the rule's error message"""
        return _("Old mother")


class YoungParent(FamilyRule):
    """test if each family's parent was 'too young' at a child's birth"""

    ID = 23
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, yng_mom, yng_dad, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.yng_dad = yng_dad
        self.yng_mom = yng_mom
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.yng_mom, self.yng_dad, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        for child_ref in self.obj.get_child_ref_list():
            child = find_person(self.db, child_ref.ref)
            child_birth_date = child.get_birth_date(self.est)
            child_birth_date_ok = child_birth_date > 0
            if not child_birth_date_ok:
                continue
            father_broken = father_birth_date_ok and (
                (child_birth_date - father_birth_date) / 365 < self.yng_dad
            )
            if father_broken:
                self.get_message = self.father_message
                return True

            mother_broken = mother_birth_date_ok and (
                (child_birth_date - mother_birth_date) / 365 < self.yng_mom
            )
            if mother_broken:
                self.get_message = self.mother_message
                return True
        return False

    def father_message(self):
        """return the rule's error message"""
        return _("Young father")

    def mother_message(self):
        """return the rule's error message"""
        return _("Young mother")


class UnbornParent(FamilyRule):
    """test if each family's parent was not yet born at a child's birth"""

    ID = 24
    SEVERITY = Rule.ERROR

    def __init__(self, db, obj, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_birth_date = mother.get_birth_date(self.est)
        father_birth_date = father.get_birth_date(self.est)
        mother_birth_date_ok = mother_birth_date > 0
        father_birth_date_ok = father_birth_date > 0

        for child_ref in self.obj.get_child_ref_list():
            child = find_person(self.db, child_ref.ref)
            child_birth_date = child.get_birth_date(self.est)
            child_birth_date_ok = child_birth_date > 0
            if not child_birth_date_ok:
                continue
            father_broken = father_birth_date_ok and (
                father_birth_date > child_birth_date
            )
            if father_broken:
                self.get_message = self.father_message
                return True

            mother_broken = mother_birth_date_ok and (
                mother_birth_date > child_birth_date
            )
            if mother_broken:
                self.get_message = self.mother_message
                return True
        return False

    def father_message(self):
        """return the rule's error message"""
        return _("Unborn father")

    def mother_message(self):
        """return the rule's error message"""
        return _("Unborn mother")


class DeadParent(FamilyRule):
    """test if each family's parent was dead at a child's birth"""

    ID = 25
    SEVERITY = Rule.ERROR

    def __init__(self, db, obj, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        mother = get_mother(self.db, self.obj)
        father = get_father(self.db, self.obj)
        mother_death_date = mother.get_death_date(self.est)
        father_death_date = father.get_death_date(self.est)
        mother_death_date_ok = mother_death_date > 0
        father_death_date_ok = father_death_date > 0

        for child_ref in self.obj.get_child_ref_list():
            child = find_person(self.db, child_ref.ref)
            child_birth_date = child.get_birth_date(self.est)
            child_birth_date_ok = child_birth_date > 0
            if not child_birth_date_ok:
                continue

            has_birth_rel_to_mother = child_ref.mrel == ChildRefType.BIRTH
            has_birth_rel_to_father = child_ref.frel == ChildRefType.BIRTH

            father_broken = (
                has_birth_rel_to_father
                and father_death_date_ok
                and ((father_death_date + 294) < child_birth_date)
            )
            if father_broken:
                self.get_message = self.father_message
                return True

            mother_broken = (
                has_birth_rel_to_mother
                and mother_death_date_ok
                and (mother_death_date < child_birth_date)
            )
            if mother_broken:
                self.get_message = self.mother_message
                return True
        return False

    def father_message(self):
        """return the rule's error message"""
        return _("Dead father")

    def mother_message(self):
        """return the rule's error message"""
        return _("Dead mother")


class LargeChildrenSpan(FamilyRule):
    """test if a family's first and last children were born far apart"""

    ID = 26
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, cb_span, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.cbs = cb_span
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.cbs, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        child_birh_dates = get_child_birth_dates(self.db, self.obj, self.est)
        child_birh_dates.sort()

        return child_birh_dates and (
            (child_birh_dates[-1] - child_birh_dates[0]) / 365 > self.cbs
        )

    def get_message(self):
        """return the rule's error message"""
        return _("Large year span for all children")


class LargeChildrenAgeDiff(FamilyRule):
    """test if any of a family's children were born far apart"""

    ID = 27
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, c_space, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.c_space = c_space
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.c_space, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        child_birh_dates = get_child_birth_dates(self.db, self.obj, self.est)
        child_birh_dates_diff = [
            child_birh_dates[i + 1] - child_birh_dates[i]
            for i in range(len(child_birh_dates) - 1)
        ]

        return child_birh_dates_diff and max(child_birh_dates_diff) / 365 > self.c_space

    def get_message(self):
        """return the rule's error message"""
        return _("Large age differences between children")


class Disconnected(PersonRule):
    """test if a person has no children and no parents"""

    ID = 28
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        return (
            len(self.obj.get_parent_family_handle_list())
            + len(self.obj.get_family_handle_list())
            == 0
        )

    def get_message(self):
        """return the rule's error message"""
        return _("Disconnected individual")


class InvalidBirthDate(PersonRule):
    """test if a person has an 'invalid' birth date"""

    ID = 29
    SEVERITY = Rule.ERROR

    def __init__(self, db, person, invdate):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self._invdate = invdate

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        if not self._invdate:  # should we check?
            return False
        # if so, let's get the birth date
        return self.obj.is_birth_date_invalid()

    def get_message(self):
        """return the rule's error message"""
        return _("Invalid birth date")


class InvalidDeathDate(PersonRule):
    """test if a person has an 'invalid' death date"""

    ID = 30
    SEVERITY = Rule.ERROR

    def __init__(self, db, person, invdate):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self._invdate = invdate

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        if not self._invdate:  # should we check?
            return False
        # if so, let's get the death date
        return self.obj.is_death_date_invalid()

    def get_message(self):
        """return the rule's error message"""
        return _("Invalid death date")


class MarriedRelation(FamilyRule):
    """test if a family has a marriage date but is not marked 'married'"""

    ID = 31
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        marr_date = self.obj.get_marriage_date()
        marr_date_ok = marr_date > 0
        married = self.obj.get_relationship() in (
            FamilyRelType.MARRIED,
            FamilyRelType.CIVIL_UNION,
        )
        if not married and marr_date_ok:
            return self.get_message
        return False

    def get_message(self):
        """return the rule's error message"""
        return _("Marriage date but not married")


class OldAgeButNoDeath(PersonRule):
    """test if a person is 'too old' but is not shown as dead"""

    ID = 32
    SEVERITY = Rule.WARNING

    def __init__(self, db, person, old_age, est):
        """initialize the rule"""
        PersonRule.__init__(self, db, person)
        self.old_age = old_age
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.old_age, self.est)

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date(self.est)
        dead = self.obj.get_death()
        death_date = self.obj.get_death_date(True)  # or burial date
        if dead or death_date or not birth_date:
            return 0
        age = (_today - birth_date) / 365
        return age > self.old_age

    def get_message(self):
        """return the rule's error message"""
        return _("Old age but no death")


class BirthEqualsDeath(PersonRule):
    """test if a person's birth date is the same as their death date"""

    ID = 33
    SEVERITY = Rule.WARNING

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date()
        death_date = self.obj.get_death_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        death_ok = death_date > 0 if death_date is not None else False
        return death_ok and birth_ok and birth_date == death_date

    def get_message(self):
        """return the rule's error message"""
        return _("Birth date equals death date")


class BirthEqualsMarriage(PersonRule):
    """test if a person's birth date is the same as their marriage date"""

    ID = 34
    SEVERITY = Rule.ERROR

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        birth_date = self.obj.get_birth_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        for fhandle in self.obj.get_family_handle_list():
            family = find_family(self.db, fhandle)
            marr_date = family.get_marriage_date()
            marr_ok = marr_date > 0 if marr_date is not None else False
            return marr_ok and birth_ok and birth_date == marr_date

    def get_message(self):
        """return the rule's error message"""
        return _("Birth date equals marriage date")


class DeathEqualsMarriage(PersonRule):
    """test if a person's death date is the same as their marriage date"""

    ID = 35
    SEVERITY = Rule.WARNING  # it's possible

    def broken(self):
        """return boolean indicating whether this rule is violated"""
        death_date = self.obj.get_death_date()
        death_ok = death_date > 0 if death_date is not None else False
        for fhandle in self.obj.get_family_handle_list():
            family = find_family(self.db, fhandle)
            marr_date = family.get_marriage_date()
            marr_ok = marr_date > 0 if marr_date is not None else False
            return marr_ok and death_ok and death_date == marr_date

    def get_message(self):
        """return the rule's error message"""
        return _("Death date equals marriage date")


class BaptTooLate(PersonRule):
    """test if a person's baptism date is too late considering family tradition"""

    ID = 36
    SEVERITY = Rule.WARNING

    def broken(self):
        parents = self.obj.get_parent_family_handle_list()
        if len(parents) != 1:
            # only check if the person has exactly one parent family
            return False

        family = find_family(self.db, parents[0])
        if not family:
            # family not found?
            return False

        children = family.get_child_ref_list()
        if len(children) <= 1:
            # only one child? nothing to compare with...
            return False

        birth_date = self.obj.get_birth_date()
        bapt_date = self.obj.get_bapt_date()
        birth_ok = birth_date > 0 if birth_date is not None else False
        bapt_ok = bapt_date > 0 if bapt_date is not None else False
        if not birth_ok or not bapt_ok or bapt_date < birth_date:
            # return on invalid or incomplete data of the test subject
            return False
        birth_bapt_distance = bapt_date - birth_date

        child_birth_bapt_distances = []
        for childref in children:
            if int(childref.get_mother_relation()) == ChildRefType.BIRTH:
                child = find_person(self.db, childref.ref)
                if self.obj.get_gramps_id() == child.get_gramps_id():
                    continue
                birth_date = child.get_birth_date()
                bapt_date = child.get_bapt_date()
                birth_ok = birth_date > 0 if birth_date is not None else False
                bapt_ok = bapt_date > 0 if bapt_date is not None else False
                if birth_ok and bapt_ok and bapt_date >= birth_date:
                    # only collect valid and complete data
                    child_birth_bapt_distances.append(bapt_date - birth_date)

        if len(child_birth_bapt_distances) == 0:
            # only continue if we have collected some distances
            return False

        median_birth_bapt_distance = statistics.median(child_birth_bapt_distances)

        if birth_bapt_distance > median_birth_bapt_distance + 120:
            return True

        return False

    def get_message(self):
        """return the rule's error message"""
        return _("Baptism too late according to family tradition")


class BuryTooLate(PersonRule):
    """test if a person's burial date is too late"""

    ID = 37
    SEVERITY = Rule.WARNING

    def broken(self):
        death_date = self.obj.get_death_date()
        bury_date = self.obj.get_bury_date()
        death_ok = death_date > 0 if death_date is not None else False
        bury_ok = bury_date > 0 if bury_date is not None else False
        if not death_ok or not bury_ok or bury_date < death_date:
            return False

        death_bury_distance = bury_date - death_date
        if death_bury_distance > 14:
            return True

        return False

    def get_message(self):
        """return the rule's error message"""
        return _("Burial too late")


class ChildrenOrderIncorrect(FamilyRule):
    """test if children are ordered incorrectly within a family"""

    ID = 38
    SEVERITY = Rule.ERROR

    def __init__(self, db, obj, est):
        """initialize the rule"""
        FamilyRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        children = self.obj.get_child_ref_list()
        if len(children) <= 1:
            # only one child? nothing to do...
            return False

        prev_birth_date = 0
        for childref in children:
            if int(childref.get_mother_relation()) == ChildRefType.BIRTH:
                child = find_person(self.db, childref.ref)
                birth_date = child.get_birth_date(self.est)
                birth_ok = birth_date > 0 if birth_date is not None else False
                if birth_ok and birth_date < prev_birth_date:
                    return True
                prev_birth_date = birth_date

        return False

    def get_message(self):
        return _("Children are not in chronological order")


class FamilyOrderIncorrect(PersonRule):
    """test if Families of a person ordered incorrectly"""

    ID = 39
    SEVERITY = Rule.WARNING

    def __init__(self, db, obj, est):
        """initialize the rule"""
        PersonRule.__init__(self, db, obj)
        self.est = est

    def _get_params(self):
        """return the rule's parameters"""
        return (self.est,)

    def broken(self):
        families = self.obj.get_family_handle_list()
        if len(families) < 2:
            # only check if the person has more than one families
            return False

        prev_compare_date = 0
        for fhandle in families:
            family = find_family(self.db, fhandle)
            if not family:
                # family not found?
                continue

            compare_date = 0
            # first try with marriage date for comparison
            marr_date = family.get_marriage_date()
            marr_ok = marr_date > 0 if marr_date is not None else False
            if marr_ok:
                compare_date = marr_date
            else:
                # if there is no, take the divorce date
                div_date = family.get_divorce_date()
                div_ok = div_date > 0 if div_date is not None else False
                if div_ok:
                    compare_date = div_date
                else:
                    # if there is no, check for the birth date of the oldest child
                    for childref in family.get_child_ref_list():
                        if int(childref.get_mother_relation()) == ChildRefType.BIRTH:
                            child = find_person(self.db, childref.ref)
                            birth_date = child.get_birth_date(self.est)
                            birth_ok = (
                                birth_date > 0 if birth_date is not None else False
                            )
                            if (
                                birth_ok
                                and birth_date < compare_date
                                or compare_date == 0
                            ):
                                compare_date = birth_date
            if compare_date != 0 and compare_date < prev_compare_date:
                return True
            prev_compare_date = compare_date
        return False

    def get_message(self):
        return _("Families are not in chronological order")


class FamilyHasEventsOfTypeUnknown(FamilyRule):
    """test if the family has events with role Unknown"""

    ID = 40
    SEVERITY = Rule.ERROR

    def broken(self):
        return self.obj.is_events_of_type_unknown()

    def get_message(self):
        return _("Family has events with role Unknown")


class PersonHasEventsOfTypeUnknown(PersonRule):
    """test if the Person has events with role Unknown"""

    ID = 41
    SEVERITY = Rule.ERROR

    def broken(self):
        return self.obj.is_events_of_type_unknown()

    def get_message(self):
        return _("Person has events with role Unknown")


class FamilyHasEventsInWrongOrder(FamilyRule):
    """test if the family has events in wrong order"""

    ID = 42
    SEVERITY = Rule.ERROR

    def broken(self):
        return self.obj.is_events_in_wrong_order()

    def get_message(self):
        return _("Family events are not in chronological order")


class PersonHasEventsInWrongOrder(PersonRule):
    """test if the person has events in wrong order"""

    ID = 43
    SEVERITY = Rule.ERROR

    def broken(self):
        return self.obj.is_events_in_wrong_order()

    def get_message(self):
        return _("Person events are not in chronological order")
