# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009  Douglas S. Blank <doug.blank@gmail.com>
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

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
import os
import logging
from collections.abc import Generator, Iterator
from time import monotonic
from typing import Any

# ------------------------------------------------------------------------
# GTK/Gnome modules
# ------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.plug import Gramplet
from gramps.gen.utils.file import media_path_full
from gramps.gen.datehandler import get_date
from gramps.gen.lib import Person
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.utils.db import family_name
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import edit_object
from gramps.gui.plug.quick import run_quick_report_by_name
from gramps.gen.const import COLON, GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase

_ = glocale.translation.sgettext

# ------------------------------------------------------------------------
#
# Constants
#
# ------------------------------------------------------------------------

LOG = logging.getLogger(__name__)

# ------------------------------------------------------------------------
#
# StatsGramplet class
#
# ------------------------------------------------------------------------


class StatsGramplet(Gramplet):
    """Display some statistics about the tree, with links to filtered quick
    reports
    """

    def init(self) -> None:
        """Keep original report links beside retained keyboard-accessible counts."""
        self._closed = False
        self._owner_db: DbReadBase | None = None
        self._revision = 0
        self._run: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None
        self._readers: list[StatsOccurrences] = []
        self.gui.WIDGET = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        container = self.gui.get_container_widget()
        container.remove(self.gui.textview)
        container.add(self.gui.WIDGET)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(_("Open a tree to read its Statistics."))
        self.gui.WIDGET.pack_start(self.status, False, False, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(2)
        self.refresh_button = Gtk.Button(label=_("Refresh Statistics"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.inspect_button = Gtk.Button(label=_("Inspect counted occurrences"))
        self.inspect_button.connect("clicked", self.cb_inspect)
        self.report_button = Gtk.Button(label=_("Original current-data report"))
        self.report_button.connect("clicked", self.cb_report)
        for button in (
            self.refresh_button,
            self.cancel_button,
            self.inspect_button,
            self.report_button,
        ):
            actions.add(button)
        self.gui.WIDGET.pack_start(actions, False, False, 0)
        self.tree = Gtk.TreeView()
        self.tree.set_search_column(0)
        self.tree.get_accessible().set_name(_("Captured native tree Statistics"))
        for index, label in enumerate((_("Statistic"), _("Captured value"))):
            column = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=index)
            column.set_resizable(True)
            self.tree.append_column(column)
        self.model = Gtk.ListStore(str, str, str)
        self.tree.set_model(self.model)
        self.tree.get_selection().connect("changed", self.cb_selection)
        self.tree.connect("row-activated", self.cb_inspect)
        self.gui.WIDGET.pack_start(self.tree, True, True, 0)
        legacy = Gtk.Expander(label=_("Original summary and quick reports"))
        legacy.add(self.gui.textview)
        self.gui.WIDGET.pack_start(legacy, False, False, 0)
        self.set_text(_("No Family Tree loaded."))
        self.set_tooltip(_("Double-click item to see matches"))
        self.gui.WIDGET.connect("destroy", self.cb_dispose)
        self.gui.WIDGET.show_all()
        self.update_actions()

    def db_changed(self) -> None:
        """Observe Person, Family, Media and preferred supporting Event changes."""
        for kind in ("person", "family", "media", "event"):
            for action in ("add", "update", "delete", "rebuild"):
                self.connect(
                    self.dbstate.db, "%s-%s" % (kind, action), self.cb_saved_records
                )
        self.connect(self.uistate, "nameformat-changed", self.cb_saved_records)

    def current(self, snapshot: dict[str, Any] | None) -> bool:
        """Own exact record actions by original tree and saved/display revision."""
        return bool(
            snapshot is not None
            and not self._closed
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
        )

    def main(self) -> Iterator[bool]:
        """Publish counts and their exact occurrences together after complete reads."""
        if self._closed or not self.dbstate.is_open():
            return
        run = {
            "db": self.dbstate.db,
            "revision": self._revision,
            "items": {},
            "media": {},
            "bytes": 0,
            "sized": 0,
            "cancelled": False,
            "counts": {},
        }
        self._run = run
        self.status.set_text(
            _(
                "Reading complete Statistics. Previous captured counts and occurrence readers remain available."
            )
        )
        self.update_actions()
        reader = self.read_occurrences(run)
        try:
            while self._run is run and not run["cancelled"] and self.current(run):
                deadline = monotonic() + 0.015
                for _operation in range(64):
                    try:
                        next(reader)
                    except StopIteration:
                        self.publish(run)
                        return
                    if monotonic() >= deadline:
                        break
                yield True
        except Exception:
            LOG.warning("Could not finish native Statistics preparation")
            self.status.set_text(
                _(
                    "Statistics could not finish reading. Previous complete counts remain available; no record was changed."
                )
            )
        finally:
            reader.close()
            if self._run is run:
                self._run = None
            self.update_actions()

    @staticmethod
    def person_entry(person: Any, detail: str = "") -> dict[str, Any]:
        """Capture the exact counted Person and its literal saved identity."""
        return {
            "name": name_displayer.display(person),
            "id": person.get_gramps_id(),
            "detail": detail,
            "targets": {"Person": person.handle},
        }

    def read_occurrences(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Preserve original counting arithmetic, multiplicity and file-size meaning."""
        db = run["db"]
        keys = (
            "all people",
            "males",
            "females",
            "people with other gender",
            "people with unknown gender",
            "incomplete names",
            "people with missing birth dates",
            "disconnected people",
            "all families",
            "people with media",
            "media references",
            "unique media",
            "media by size",
            "missing media",
        )
        items = run["items"] = {key: [] for key in keys}
        counts = run["counts"]
        counts["all people"] = db.get_number_of_people()
        counts["all families"] = db.get_number_of_families()
        counts["unique media"] = db.get_number_of_media()
        cursor = db.iter_media()
        try:
            for media in cursor:
                fullname = media_path_full(db, media.get_path())
                entry = {
                    "name": media.get_description(),
                    "id": media.get_gramps_id(),
                    "targets": {"Media": media.handle},
                    "bytes": None,
                    "detail": _("Stored path: %(stored)s\nResolved path: %(resolved)s")
                    % {"stored": media.get_path(), "resolved": fullname},
                }
                try:
                    size = os.path.getsize(fullname)
                    entry["bytes"] = size
                    run["bytes"] += size
                    run["sized"] += 1
                    entry["detail"] += (
                        "\n"
                        + _(
                            "Captured file size: %d bytes; counted once for this Media record."
                        )
                        % size
                    )
                except OSError as error:
                    entry["detail"] += "\n" + _(
                        "Native file-size read failed (error %(number)s): %(reason)s"
                    ) % {
                        "number": error.errno,
                        "reason": error.strerror or _("File size unavailable"),
                    }
                    items["missing media"].append(entry)
                run["media"][media.handle] = entry
                items["unique media"].append(entry)
                items["media by size"].append(entry)
                yield None
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()
        cursor = db.iter_people()
        try:
            for person in cursor:
                entry = self.person_entry(person)
                items["all people"].append(entry)
                gender = person.get_gender()
                key = (
                    "females"
                    if gender == Person.FEMALE
                    else (
                        "males"
                        if gender == Person.MALE
                        else (
                            "people with other gender"
                            if gender == Person.OTHER
                            else "people with unknown gender"
                        )
                    )
                )
                items[key].append(entry)
                references = person.get_media_list()
                if references:
                    items["people with media"].append(entry)
                for position, reference in enumerate(references):
                    media = run["media"].get(reference.ref)
                    occurrence = self.person_entry(
                        person,
                        _(
                            "Person MediaRef position: %d (one-based). Each occurrence counts separately, including repeated references."
                        )
                        % (position + 1),
                    )
                    if media is not None:
                        occurrence["targets"]["Media"] = reference.ref
                        occurrence["detail"] += (
                            "\n" + _("Media: %(name)s [%(id)s]") % media
                        )
                    else:
                        occurrence["detail"] += "\n" + _(
                            "The referenced Media record is unavailable; this saved Person reference still contributes to the native count."
                        )
                    occurrence["detail"] += "\n" + _(
                        "Crop: %(crop)s\nPrivate reference: %(private)s"
                    ) % {
                        "crop": str(reference.get_rectangle()),
                        "private": _("Yes") if reference.get_privacy() else _("No"),
                    }
                    items["media references"].append(occurrence)
                    yield None
                for name_position, name in enumerate(
                    [person.get_primary_name()] + person.get_alternate_names()
                ):
                    label = (
                        _("Primary Name")
                        if name_position == 0
                        else _("Alternate Name %d") % name_position
                    )
                    detail = _(
                        "Name slot: %(slot)s\nSaved first name: %(first)s\nSaved name: %(name)s"
                    ) % {
                        "slot": label,
                        "first": name.get_first_name(),
                        "name": name.get_regular_name(),
                    }
                    if not name.get_first_name().strip():
                        items["incomplete names"].append(
                            self.person_entry(
                                person,
                                detail
                                + "\n"
                                + _(
                                    "Missing first name. The original statistic counts this Name once and does not also count its surnames."
                                ),
                            )
                        )
                    elif name.get_surname_list():
                        for surname_position, surname in enumerate(
                            name.get_surname_list()
                        ):
                            if not surname.get_surname().strip():
                                items["incomplete names"].append(
                                    self.person_entry(
                                        person,
                                        detail
                                        + "\n"
                                        + _(
                                            "Missing surname component at position %d (one-based). Separate missing components count separately."
                                        )
                                        % (surname_position + 1),
                                    )
                                )
                            yield None
                    else:
                        items["incomplete names"].append(
                            self.person_entry(
                                person,
                                detail
                                + "\n"
                                + _(
                                    "No surname components. The original statistic counts this Name once."
                                ),
                            )
                        )
                    yield None
                if (
                    not person.get_main_parents_family_handle()
                    and not person.get_family_handle_list()
                ):
                    items["disconnected people"].append(
                        self.person_entry(
                            person,
                            _(
                                "No main parent Family and no partner Families. Alternate parent Families do not change this native criterion."
                            ),
                        )
                    )
                birth_ref = person.get_birth_ref()
                birth = None
                if birth_ref:
                    try:
                        birth = db.get_event_from_handle(birth_ref.ref)
                    except HandleError:
                        birth = None
                if birth is None or not get_date(birth):
                    detail = (
                        _("No preferred Birth reference.")
                        if birth_ref is None
                        else (
                            _("Preferred Birth Event is unavailable.")
                            if birth is None
                            else _(
                                "The preferred Birth Event has no displayed native date. No new date validity or estimation rule is applied."
                            )
                        )
                    )
                    occurrence = self.person_entry(person, detail)
                    if birth is not None:
                        occurrence["targets"]["Event"] = birth_ref.ref
                        occurrence["detail"] += "\n" + _(
                            "Supporting Event: [%(id)s] %(description)s"
                        ) % {
                            "id": birth.get_gramps_id(),
                            "description": birth.get_description(),
                        }
                    items["people with missing birth dates"].append(occurrence)
                yield None
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()
        cursor = db.iter_families()
        try:
            for family in cursor:
                items["all families"].append(
                    {
                        "name": family_name(family, db),
                        "id": family.get_gramps_id(),
                        "detail": _("One saved Family record."),
                        "targets": {"Family": family.handle},
                    }
                )
                yield None
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()
        if hasattr(db, "surname_list"):
            surnames = set(db.surname_list)
            items["unique surnames"] = []
            for surname in sorted(surnames, key=glocale.sort_key):
                items["unique surnames"].append(
                    {
                        "name": surname,
                        "id": "",
                        "targets": {},
                        "detail": _(
                            "One unique literal entry in the native surname list. This statistic is not the Name group-name count used by its original quick report."
                        ),
                    }
                )
                yield None
        for key, entries in items.items():
            if key not in counts:
                counts[key] = len(entries)
        counts["media by size"] = (
            "0"
            if not run["sized"]
            else (
                _("less than 1")
                if run["bytes"] <= 999999
                else str(run["bytes"] // 1000000)
            )
        )

    def publish(self, run: dict[str, Any]) -> None:
        """Replace the whole captured review while retaining exact metric selection."""
        if self._run is not run or not self.current(run):
            return
        selected = self.selected_key()
        selected_iter = None
        model = Gtk.ListStore(str, str, str)
        for key, caption in self.metric_labels():
            if key in run["counts"]:
                value = str(run["counts"][key])
                if key == "media by size":
                    value += " " + _("MB", "Megabyte")
                node = model.append([caption, value, key])
                if key == selected:
                    selected_iter = node
        self._snapshot = run
        self._run = None
        self.model = model
        self.tree.set_model(model)
        if selected_iter is not None:
            self.tree.get_selection().select_iter(selected_iter)
        self.render_original(run)
        self.status.set_text(
            _(
                "Complete captured Statistics. Inspect explains the counted occurrences; original reports recompute current data. File sizes require Refresh after external file changes."
            )
        )
        self.update_actions()

    @staticmethod
    def metric_labels() -> tuple[tuple[str, str], ...]:
        """Retain all original statistic captions and quick-report identities."""
        return (
            ("all people", _("Number of individuals")),
            ("males", _("Males")),
            ("females", _("Females")),
            ("people with other gender", _("Individuals with other gender")),
            ("people with unknown gender", _("Individuals with unknown gender")),
            ("incomplete names", _("Incomplete names")),
            ("people with missing birth dates", _("Individuals missing birth dates")),
            ("disconnected people", _("Disconnected individuals")),
            ("all families", _("Number of families")),
            ("unique surnames", _("Unique surnames")),
            ("people with media", _("Individuals with media objects")),
            ("media references", _("Total number of media object references")),
            ("unique media", _("Number of unique media objects")),
            ("media by size", _("Total size of media objects")),
            ("missing media", _("Missing Media Objects")),
        )

    def render_original(self, run: dict[str, Any]) -> None:
        """Keep the original text summary and all current-data quick-report links."""
        database = run["db"]
        counts = run["counts"]
        with_media, total_media = (
            counts["people with media"],
            counts["media references"],
        )
        incomp_names, disconnected = (
            counts["incomplete names"],
            counts["disconnected people"],
        )
        missing_bday = counts["people with missing birth dates"]
        males, females = counts["males"], counts["females"]
        others, unknowns = (
            counts["people with other gender"],
            counts["people with unknown gender"],
        )
        mobjects, mbytes = counts["unique media"], counts["media by size"]
        notfound = run["items"]["missing media"]
        self.clear_text()
        self.append_text(_("Individuals") + "\n")
        self.append_text("----------------------------\n")
        self.link(_("Number of individuals") + COLON, "Filter", "all people")
        self.append_text(" %s" % counts["all people"])
        self.append_text("\n")
        self.link(_("%s:") % _("Males"), "Filter", "males")
        self.append_text(" %s" % males)
        self.append_text("\n")
        self.link(_("%s:") % _("Females"), "Filter", "females")
        self.append_text(" %s" % females)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Individuals with other gender"),
            "Filter",
            "people with other gender",
        )
        self.append_text(" %s" % others)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Individuals with unknown gender"),
            "Filter",
            "people with unknown gender",
        )
        self.append_text(" %s" % unknowns)
        self.append_text("\n")
        self.link(_("%s:") % _("Incomplete names"), "Filter", "incomplete names")
        self.append_text(" %s" % incomp_names)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Individuals missing birth dates"),
            "Filter",
            "people with missing birth dates",
        )
        self.append_text(" %s" % missing_bday)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Disconnected individuals"), "Filter", "disconnected people"
        )
        self.append_text(" %s" % disconnected)
        self.append_text("\n")
        self.append_text("\n%s\n" % _("Family Information"))
        self.append_text("----------------------------\n")
        self.link(_("%s:") % _("Number of families"), "Filter", "all families")
        self.append_text(" %s" % counts["all families"])
        self.append_text("\n")
        if hasattr(database, "surname_list"):
            self.link(_("%s:") % _("Unique surnames"), "Filter", "unique surnames")
            self.append_text(" %s" % counts["unique surnames"])
            self.append_text("\n")
        self.append_text("\n%s\n" % _("Media Objects"))
        self.append_text("----------------------------\n")
        self.link(
            _("%s:") % _("Individuals with media objects"),
            "Filter",
            "people with media",
        )
        self.append_text(" %s" % with_media)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Total number of media object references"),
            "Filter",
            "media references",
        )
        self.append_text(" %s" % total_media)
        self.append_text("\n")
        self.link(
            _("%s:") % _("Number of unique media objects"), "Filter", "unique media"
        )
        self.append_text(" %s" % mobjects)
        self.append_text("\n")

        self.link(
            _("%s:") % _("Total size of media objects"), "Filter", "media by size"
        )
        self.append_text(" %s %s" % (mbytes, _("MB", "Megabyte")))
        self.append_text("\n")
        self.link(_("%s:") % _("Missing Media Objects"), "Filter", "missing media")
        self.append_text(" %s\n" % len(notfound))
        self.append_text("", scroll_to="begin")

    def selected_key(self) -> str | None:
        """Return the exact selected metric rather than interpreting its caption."""
        model, node = self.tree.get_selection().get_selected()
        return model[node][2] if node is not None else None

    def cb_selection(self, *args: Any) -> None:
        """Keep keyboard selection and native report/occurrence actions aligned."""
        self.update_actions()

    def update_actions(self) -> None:
        """Separate captured reading, original current-data reports and refresh."""
        if self._closed:
            return
        opened = self.dbstate.is_open()
        key = self.selected_key()
        same_tree = (
            self._snapshot is not None
            and opened
            and self._snapshot["db"] is self.dbstate.db
        )
        self.refresh_button.set_sensitive(opened and self._run is None)
        self.cancel_button.set_sensitive(self._run is not None)
        self.inspect_button.set_sensitive(
            bool(same_tree and self._snapshot and key in self._snapshot["items"])
        )
        self.report_button.set_sensitive(
            bool(same_tree and key is not None and not self.uistate.busy)
        )
        for reader in tuple(self._readers):
            reader.update_actions()

    def cb_inspect(self, *args: Any) -> None:
        """Open an independent reader of the exact captured metric occurrences."""
        key = self.selected_key()
        snapshot = self._snapshot
        if (
            self._closed
            or snapshot is None
            or key is None
            or key not in snapshot["items"]
            or not self.dbstate.is_open()
            or snapshot["db"] is not self.dbstate.db
        ):
            return
        try:
            reader = StatsOccurrences(self, snapshot, key)
            self._readers.append(reader)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the captured Statistics occurrences")
            self.status.set_text(
                _(
                    "The occurrence reader could not open. Complete Statistics remain available."
                )
            )

    def cb_report(self, button: Gtk.Button) -> None:
        """Retain the original named filter quick report as an explicit fresh read."""
        key = self.selected_key()
        if (
            key is None
            or self._closed
            or not self.dbstate.is_open()
            or self.uistate.busy
        ):
            return
        try:
            run_quick_report_by_name(self.dbstate, self.uistate, "filterbyname", key)
        except Exception:
            LOG.warning("Could not open the original Statistics quick report")
            self.status.set_text(
                _(
                    "The original current-data report could not open. Captured Statistics remain intact."
                )
            )

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Capture fresh saved records and file sizes with the native scheduler."""
        self._revision += 1
        self.update()

    def update(self, *args: Any) -> None:
        """Preserve native inactive-instance and automatic-refresh scheduling."""
        if not self._closed:
            self.update_actions()
            super().update(*args)

    def cb_cancel(self, button: Gtk.Button) -> None:
        """Stop replacement reading while retaining all complete prior counts."""
        self.interrupt()

    def interrupt(self, *args: Any) -> None:
        """Close suspended nested readers without erasing completed snapshots."""
        if self._run is not None:
            self._run["cancelled"] = True
            self._run = None
            if not self._closed:
                self.status.set_text(
                    _(
                        "Statistics reading stopped. Previous complete counts and occurrences remain available."
                    )
                )
        super().interrupt(*args)
        generator = getattr(self, "_generator", None)
        if generator is not None and getattr(generator, "gi_running", True) is False:
            generator.close()
        if not self._closed:
            self.update_actions()

    def cb_saved_records(self, *args: Any) -> None:
        """Retire stale saved-record actions and schedule one native replacement."""
        self._revision += 1
        if not self._closed:
            self.status.set_text(
                _(
                    "Saved records or their display changed. Captured counts remain readable while Statistics refreshes."
                )
            )
            self.update()

    def _db_changed(self, db: Any) -> None:
        """Erase old private summaries before reconnecting to another native tree."""
        if self._closed:
            return
        if db is None or not db.is_open() or self._owner_db is not db:
            self.retire_results()
        self.disconnect_all()
        self._owner_db = db
        super()._db_changed(db)

    def _no_db(self) -> None:
        """Retire private data immediately when the original tree closes."""
        if not self._closed:
            self.retire_results()
            super()._no_db()

    def retire_results(self) -> None:
        """Erase every instance-owned captured name, path and occurrence reader."""
        self._revision += 1
        self.interrupt()
        self._snapshot = None
        for reader in tuple(self._readers):
            reader.close()
        self.model.clear()
        self.clear_text()
        if not self._closed:
            self.status.set_text(_("Open a tree to read its Statistics."))
            self.update_actions()

    def cb_dispose(self, widget: Gtk.Widget) -> None:
        """Release this instance without changing placement or native settings."""
        self._closed = True
        self.retire_results()
        self.disconnect_all()


# ------------------------------------------------------------------------
# StatsOccurrences
# ------------------------------------------------------------------------
class StatsOccurrences(ManagedWindow):
    """Inspect exact counted slots and per-record media measurements."""

    def __init__(
        self, owner: StatsGramplet, snapshot: dict[str, Any], key: str
    ) -> None:
        """Keep an independent captured metric reader owned by its original tree."""
        ManagedWindow.__init__(self, owner.uistate, [], self)
        self.owner = owner
        self.snapshot = snapshot
        self.key = key
        self.entries = snapshot["items"][key]
        self._position = 0
        self._complete = False
        self._closed = False
        self._record_failure = False
        self._source = 0
        caption = dict(owner.metric_labels())[key]
        window = Gtk.Dialog(transient_for=self.uistate.window)
        content = window.get_content_area()
        content.set_spacing(6)
        content.set_border_width(8)
        title = Gtk.Label(label=caption, xalign=0)
        content.pack_start(title, False, False, 0)
        self.set_window(window, title, _("Counted Statistics occurrences"))
        self.setup_configs("interface.stats-occurrences", 760, 520)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 0)
        self.model = Gtk.ListStore(int, str, str)
        self.tree = Gtk.TreeView(model=self.model)
        self.tree.set_search_column(1)
        self.tree.get_accessible().set_name(_("Exact counted Statistics occurrences"))
        for index, label in enumerate(
            (_("Occurrence"), _("Record or value"), _("Record ID"))
        ):
            column = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=index)
            column.set_sort_column_id(index)
            column.set_resizable(True)
            self.tree.append_column(column)
        self.tree.get_selection().connect("changed", self.cb_selected)
        self.tree.connect("row-activated", self.cb_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.detail = Gtk.TextView(editable=False, cursor_visible=True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.get_accessible().set_name(_("Exact statistic counting explanation"))
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_min_content_height(130)
        detail_scroll.add(self.detail)
        content.pack_start(detail_scroll, True, True, 0)
        self.buttons = {}
        for kind, label in (
            ("Person", _("Open Person")),
            ("Family", _("Open Family")),
            ("Media", _("Open Media")),
            ("Event", _("Open supporting Birth Event")),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.cb_open_record, kind)
            window.get_action_area().pack_start(button, False, False, 0)
            self.buttons[kind] = button
        close = Gtk.Button(label=_("Close"))
        close.connect("clicked", self.close)
        window.get_action_area().pack_end(close, False, False, 0)
        self.show()
        self.update_actions()
        self._source = GLib.idle_add(self.cb_read_batch)

    def cb_read_batch(self) -> bool:
        """Prepare captured rows in bounded slices without rereading the database."""
        if self._closed:
            return False
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                if self._position == len(self.entries):
                    self._source = 0
                    self._complete = True
                    self.update_actions()
                    return False
                entry = self.entries[self._position]
                self.model.append([self._position + 1, entry["name"], entry["id"]])
                self._position += 1
                if monotonic() >= deadline:
                    break
            self.status.set_text(
                _("Preparing captured occurrences: %(read)d of %(count)d.")
                % {"read": self._position, "count": len(self.entries)}
            )
            return True
        except Exception:
            LOG.warning("Could not prepare captured Statistics occurrence rows")
            self._source = 0
            self.status.set_text(
                _(
                    "The captured reader could not finish. Reopen the statistic; no record was changed."
                )
            )
            return False

    def selected(self) -> dict[str, Any] | None:
        """Keep occurrence identity independent of display sorting and duplicate names."""
        model, node = self.tree.get_selection().get_selected()
        return self.entries[model[node][0] - 1] if node is not None else None

    def update_actions(self) -> None:
        """Keep captured explanations readable while retiring stale record actions."""
        if self._closed:
            return
        entry = self.selected()
        current = (
            self._complete
            and not self._record_failure
            and self.owner.current(self.snapshot)
            and not self.uistate.busy
        )
        for kind, button in self.buttons.items():
            button.set_sensitive(
                bool(current and entry is not None and kind in entry["targets"])
            )
        if self._complete:
            value = str(self.snapshot["counts"][self.key])
            if self.key == "media by size":
                value += " " + _("MB", "Megabyte")
            message = _(
                "Captured native statistic: %(value)s; %(rows)d exact occurrences. Repeated references and missing Name components retain their original multiplicity."
            ) % {"value": value, "rows": len(self.entries)}
            if self.key == "media by size":
                message += "\n" + _(
                    "%(bytes)d captured bytes from %(count)d successful per-Media-record file-size reads. Different Media records can refer to the same file."
                ) % {"bytes": self.snapshot["bytes"], "count": self.snapshot["sized"]}
            if not self.owner.current(self.snapshot) or self._record_failure:
                message += "\n" + _(
                    "This captured result is outdated. Its explanations remain readable; refresh Statistics before opening records from a new result."
                )
            self.status.set_text(message)

    def cb_selected(self, *args: Any) -> None:
        """Explain the selected exact slot, reference, surname value or file read."""
        entry = self.selected()
        self.detail.get_buffer().set_text(
            ("%s [%s]\n\n%s" % (entry["name"], entry["id"], entry["detail"]))
            if entry is not None
            else ""
        )
        self.update_actions()

    def cb_activated(self, *args: Any) -> None:
        """Open the occurrence's owning native record without substituting another row."""
        entry = self.selected()
        if entry is not None:
            for kind in ("Person", "Family", "Media", "Event"):
                if kind in entry["targets"]:
                    self.open_record(kind)
                    break

    def cb_open_record(self, button: Gtk.Button, kind: str) -> None:
        """Open the explicitly chosen owner or supporting native record."""
        self.open_record(kind)

    def open_record(self, kind: str) -> None:
        """Reread the exact handle and retain native editor permissions/save semantics."""
        entry = self.selected()
        if (
            entry is None
            or kind not in entry["targets"]
            or not self._complete
            or self._record_failure
            or not self.owner.current(self.snapshot)
            or self.uistate.busy
        ):
            return
        handle = entry["targets"][kind]
        try:
            record = getattr(self.snapshot["db"], "get_%s_from_handle" % kind.lower())(
                handle
            )
            if record is None:
                self._record_failure = True
                self.update_actions()
                return
            edit_object(self.owner.dbstate, self.uistate, kind, handle)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the exact counted Statistics record")
            self._record_failure = True
            self.update_actions()

    def close(self, *args: Any) -> None:
        """Erase private captured content and release this exact independent reader."""
        if self._closed:
            return
        self._closed = True
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        self.model.clear()
        self.detail.get_buffer().set_text("")
        self.entries = []
        self.snapshot = {}
        if self in self.owner._readers:
            self.owner._readers.remove(self)
        ManagedWindow.close(self, *args)
