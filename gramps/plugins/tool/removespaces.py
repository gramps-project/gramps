#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009   Stephane Charette
# Copyright (C) 2019-       Serge Noiraud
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

"""Exact manual correction and retained native input-data findings."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Generator, Iterator
import hashlib
import logging
import pickle
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.utils.place import conv_lat_lon
from gramps.gui.display import display_help
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.plug import tool
from gramps.gui.utils import edit_object

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Remove_leading_and_trailing_spaces", "manual")
COORDINATE_CHARACTERS = (
    ",",
    "\u2010",
    "\u2011",
    "\u2012",
    "\u2013",
    "\u2014",
    "\u2015",
)


def validate_lat_lon(field: str) -> bool:
    """Retain the original comma and Unicode dash-character predicate."""
    return any(character in field for character in COORDINATE_CHARACTERS)


# -------------------------------------------------------------------------
# RemoveSpaces
# -------------------------------------------------------------------------
class RemoveSpaces(ManagedWindow):
    """Read exact native input findings and manually edit their captured owners."""

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Retain separate Person/Place readers without automatic normalisation."""
        self.title = _("Clean input data")
        ManagedWindow.__init__(self, user.uistate, [], self.__class__)
        self.dbstate = dbstate
        self.db = dbstate.db
        self._closed = False
        self._retired = False
        self._revision = 0
        self._source = 0
        self._scheduled = 0
        self._reader: Generator[None, None, None] | None = None
        self._run: dict[str, Any] | None = None
        self._plan: dict[str, Any] | None = None
        self._handlers: list[tuple[Any, int]] = []
        self._publishing = False
        window = Gtk.Dialog()
        content = window.get_content_area()
        content.set_border_width(8)
        content.set_spacing(6)
        title = Gtk.Label(label=self.title, xalign=0)
        self.set_window(window, title, self.title)
        content.pack_start(title, False, False, 0)
        description = Gtk.Label(
            label=_(
                "Read primary-Name fields and Place names/coordinates. Select an exact "
                "finding and open its native editor to correct it manually. Saved "
                "changes refresh the complete result; resolved findings show their "
                "fresh literal value. Alternate Names are outside the original scan. "
                "This tool does not automatically change any record."
            ),
            xalign=0,
        )
        description.set_line_wrap(True)
        content.pack_start(description, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        content.pack_start(self.status, False, False, 0)
        self.tabs = Gtk.Notebook()
        self.models = {}
        self.tables = {}
        for kind, caption in (("person", _("Person")), ("place", _("Place"))):
            model = Gtk.ListStore(int, str, str, str, str, str, str)
            tree = Gtk.TreeView(model=model)
            tree.set_search_column(2)
            tree.get_accessible().set_name(
                caption + " " + _("exact input-data findings")
            )
            for index, heading in (
                (1, _("ID")),
                (2, _("Record")),
                (3, _("Exact field")),
                (4, _("Current literal value")),
                (5, _("Finding")),
                (6, _("Resolution")),
            ):
                column = Gtk.TreeViewColumn(heading, Gtk.CellRendererText(), text=index)
                column.set_resizable(True)
                column.set_sort_column_id(index)
                tree.append_column(column)
            tree.get_selection().connect("changed", self.cb_selection)
            tree.connect("row-activated", self.cb_row_activated, kind)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.add(tree)
            self.tabs.append_page(scroll, Gtk.Label(label=caption))
            self.models[kind] = model
            self.tables[kind] = tree
        self.tabs.connect("switch-page", self.cb_switch_page)
        content.pack_start(self.tabs, True, True, 0)
        self.detail = Gtk.TextView(editable=False, cursor_visible=True)
        self.detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.detail.get_accessible().set_name(
            _("Exact literal field finding and resolution")
        )
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_min_content_height(140)
        detail_scroll.add(self.detail)
        content.pack_start(detail_scroll, True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(3)
        self.refresh_button = Gtk.Button(label=_("Refresh complete findings"))
        self.refresh_button.connect("clicked", self.cb_refresh)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.open_button = Gtk.Button(label=_("Open exact native editor"))
        self.open_button.connect("clicked", self.cb_open)
        for button in (self.refresh_button, self.cancel_button, self.open_button):
            actions.add(button)
        content.pack_start(actions, False, False, 0)
        help_button = Gtk.Button(label=_("Help"))
        help_button.connect("clicked", self.cb_help)
        close_button = Gtk.Button(label=_("Close"))
        close_button.connect("clicked", self.close)
        for button in (help_button, close_button):
            window.get_action_area().pack_start(button, False, False, 0)
        self.observe(dbstate, ("database-changed", "no-database"), self.cb_tree_changed)
        self.observe(
            self.db,
            tuple(
                "%s-%s" % (kind, action)
                for kind in ("person", "place")
                for action in ("add", "update", "delete", "rebuild")
            ),
            self.cb_saved,
        )
        self.observe(self.uistate, ("nameformat-changed",), self.cb_saved)
        window.resize(1000, 680)
        self.show()
        self.start_read()

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Retain the original tool's native Window-menu route."""
        return (self.title, self.title)

    def observe(self, owner: Any, signals: tuple[str, ...], callback: Any) -> None:
        """Disconnect observers from their exact lifetime owners."""
        for signal in signals:
            token = owner.connect(signal, callback)
            if token is not None:
                self._handlers.append((owner, token))

    def same_tree(self) -> bool:
        """Keep all private findings and editors tied to the original open tree."""
        return bool(
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def current(self, run: dict[str, Any] | None) -> bool:
        """Refuse publication or editing against a changed saved inventory."""
        return bool(
            run is not None and self.same_tree() and run["revision"] == self._revision
        )

    @staticmethod
    def signature(record: Any) -> bytes:
        """Compare every captured field before opening the native owner editor."""
        return hashlib.sha256(pickle.dumps(record.serialize(), protocol=4)).digest()

    def field(
        self,
        run: dict[str, Any],
        kind: str,
        record: Any,
        field: str,
        position: int,
        caption: str,
        value: str,
        reasons: list[str],
    ) -> None:
        """Keep field identity, literal value and original scan diagnostics."""
        handle = record.get_handle()
        key = (kind, handle, field, position)
        primary = (
            record.get_primary_name().get_name()
            if kind == "person"
            else record.get_name().get_value()
        )
        run["fields"][key] = {
            "key": key,
            "kind": kind,
            "handle": handle,
            "field": caption,
            "value": value,
            "reason": "; ".join(reasons),
            "label": primary,
            "id": record.get_gramps_id(),
            "active": bool(reasons),
        }

    def read_fields(self, run: dict[str, Any]) -> Iterator[None]:
        """Retain original primary-Name and coordinate predicates on exact fields."""
        for handle in self.db.get_person_handles():
            person = self.db.get_person_from_handle(handle)
            run["signatures"][("person", handle)] = self.signature(person)
            primary = person.get_primary_name()
            value = primary.get_first_name()
            self.field(
                run,
                "person",
                person,
                "first",
                0,
                _("Primary given name"),
                value,
                [_("Leading and/or trailing spaces")] if value != value.strip() else [],
            )
            yield None
            surnames = primary.get_surname_list()
            primary_surname = primary.get_primary_surname()
            primary_value = primary_surname.get_surname()
            primary_position = next(
                (
                    index
                    for index, component in enumerate(surnames)
                    if component is primary_surname
                ),
                -1,
            )
            self.field(
                run,
                "person",
                person,
                "primary-surname",
                primary_position,
                _("Primary surname component %d") % (primary_position + 1),
                primary_value,
                (
                    [_("Leading and/or trailing spaces")]
                    if primary_value != primary_value.strip()
                    else []
                ),
            )
            yield None
            for position, component in enumerate(surnames):
                value = component.get_surname()
                if value != primary_value:
                    self.field(
                        run,
                        "person",
                        person,
                        "additional-surname",
                        position,
                        _("Additional primary-Name surname component %d")
                        % (position + 1),
                        value,
                        (
                            [_("Leading and/or trailing spaces")]
                            if value != value.strip()
                            else []
                        ),
                    )
                yield None
            value = primary.get_group_as()
            self.field(
                run,
                "person",
                person,
                "group",
                0,
                _("Primary Name group as"),
                value,
                [_("Leading and/or trailing spaces")] if value != value.strip() else [],
            )
            yield None
        for handle in self.db.get_place_handles():
            place = self.db.get_place_from_handle(handle)
            run["signatures"][("place", handle)] = self.signature(place)
            value = place.get_name().get_value()
            self.field(
                run,
                "place",
                place,
                "name",
                0,
                _("Main Place name"),
                value,
                [_("Leading and/or trailing spaces")] if value != value.strip() else [],
            )
            yield None
            latitude = place.get_latitude()
            longitude = place.get_longitude()
            try:
                converted_latitude, converted_longitude = conv_lat_lon(
                    latitude, longitude, "D.D8"
                )
            except (ValueError, TypeError, OverflowError):
                converted_latitude = converted_longitude = None
            for field, caption, value, converted in (
                ("latitude", _("Latitude"), latitude, converted_latitude),
                ("longitude", _("Longitude"), longitude, converted_longitude),
            ):
                reasons = []
                if value and not converted:
                    reasons.append(
                        _("Invalid format according to the native coordinate converter")
                    )
                if value != value.strip():
                    reasons.append(_("Leading and/or trailing spaces"))
                if "," in value:
                    reasons.append(_("Comma instead of dot"))
                if validate_lat_lon(value):
                    reasons.append(
                        _("Unsupported coordinate characters: %s")
                        % ", ".join(
                            "U+%04X" % ord(character)
                            for character in COORDINATE_CHARACTERS
                            if character in value
                        )
                    )
                self.field(run, "place", place, field, 0, caption, value, reasons)
                yield None

    def read_complete(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Stage all active findings and resolution against the previous complete scan."""
        yield from self.read_fields(run)
        previous: dict[tuple[Any, ...], dict[str, Any]] = (
            {row["key"]: row for row in self._plan["rows"] if row["active"]}
            if self._plan
            else {}
        )
        for key, field in run["fields"].items():
            if field["active"] or key in previous:
                row = dict(field)
                row["before"] = (
                    previous[key]["value"] if key in previous else field["value"]
                )
                row["state"] = (
                    (_("Remaining") if key in previous else _("New"))
                    if field["active"]
                    else _("Resolved in saved data")
                )
                row["reason"] = field["reason"] or previous[key]["reason"]
                self.append_row(run, row)
                previous.pop(key, None)
            yield None
        for key, old in previous.items():
            row = dict(old)
            row["active"] = False
            row["before"] = old["value"]
            row["value"] = ""
            row["state"] = _("Owner or field removed; not a confirmed value correction")
            self.append_row(run, row)
            yield None

    @staticmethod
    def append_row(run: dict[str, Any], row: dict[str, Any]) -> None:
        """Attach stable exact finding identity to its separate native table."""
        index = len(run["rows"])
        run["rows"].append(row)
        run["models"][row["kind"]].append(
            [
                index,
                row["id"],
                row["label"],
                row["field"],
                row["value"],
                row["reason"],
                row["state"],
            ]
        )

    def start_read(self) -> None:
        """Prepare a complete replacement while earlier findings remain readable."""
        if not self.same_tree() or self.uistate.busy:
            return
        self.cancel_read()
        if self._scheduled:
            GLib.source_remove(self._scheduled)
            self._scheduled = 0
        run = {
            "revision": self._revision,
            "fields": {},
            "signatures": {},
            "rows": [],
            "models": {
                kind: Gtk.ListStore(int, str, str, str, str, str, str)
                for kind in self.models
            },
        }
        self._run = run
        self._reader = self.read_complete(run)
        self.status.set_text(
            _(
                "Reading complete Person/Place findings. Previous complete results remain; corrections use native editors only."
            )
        )
        self._source = GLib.idle_add(self.cb_read_batch)
        self.update_actions()

    def cb_read_batch(self) -> bool:
        """Yield bounded slices and publish only an intact complete scan."""
        run = self._run
        reader = self._reader
        if run is None or reader is None:
            return False
        try:
            if not self.current(run):
                self.cancel_read()
                self.update_actions()
                return False
            deadline = monotonic() + 0.015
            for _operation in range(64):
                try:
                    next(reader)
                except StopIteration:
                    if self._run is not run or not self.current(run):
                        return False
                    self._run = None
                    self._reader = None
                    self._source = 0
                    self.publish(run)
                    return False
                if self._run is not run or not self.current(run):
                    reader.close()
                    return False
                if monotonic() >= deadline:
                    break
            return True
        except Exception:
            LOG.warning("Native input finding scan did not finish")
            self.cancel_read()
            if not self._closed:
                self.status.set_text(
                    _(
                        "The complete scan could not finish. Earlier findings remain; no data was changed. Resolve unavailable records and refresh again."
                    )
                )
                self.update_actions()
            return False

    def publish(self, run: dict[str, Any]) -> None:
        """Restore each table's surviving exact selection and current sort order."""
        selected = {kind: self.selected(kind) for kind in self.tables}
        self._publishing = True
        try:
            self._plan = run
            for kind, tree in self.tables.items():
                selection = selected[kind]
                key = selection["key"] if selection else None
                sort, order = self.models[kind].get_sort_column_id()
                if sort is not None and sort >= 0:
                    run["models"][kind].set_sort_column_id(sort, order)
                self.models[kind] = run["models"][kind]
                tree.set_model(self.models[kind])
                if key is not None:
                    for node in self.models[kind]:
                        if run["rows"][node[0]]["key"] == key:
                            tree.get_selection().select_iter(node.iter)
                            break
        finally:
            self._publishing = False
        active = sum(row["active"] for row in run["rows"])
        resolved = sum(
            row["state"] == _("Resolved in saved data") for row in run["rows"]
        )
        self.status.set_text(
            _(
                "Complete scan: %(active)d active field findings; %(resolved)d resolved since the previous complete scan. Corrections remain explicit native editor saves."
            )
            % {"active": active, "resolved": resolved}
        )
        self.cb_selection()

    def selected(self, kind: str | None = None) -> dict[str, Any] | None:
        """Resolve the current exact finding from its actual table and stable row."""
        if kind is None:
            kind = "person" if self.tabs.get_current_page() == 0 else "place"
        model, node = self.tables[kind].get_selection().get_selected()
        return (
            self._plan["rows"][model[node][0]]
            if node is not None and self._plan
            else None
        )

    def cb_selection(self, *args: Any) -> None:
        """Show selectable literal before/current values and field provenance."""
        if self._closed or self._publishing:
            return
        row = self.selected()
        text = (
            _(
                "Record: %(label)s\nID: %(id)s\nExact handle: %(handle)s\nField: %(field)s\nPreviously captured literal value: [%(before)s]\nCurrent saved literal value: [%(value)s]\nFinding: %(reason)s\nResolution: %(state)s\n\nNo automatic trimming, coordinate conversion or data write is performed. Use the full native editor to review a manual correction."
            )
            % row
            if row
            else ""
        )
        self.detail.get_buffer().set_text(text)
        self.update_actions()

    def cb_switch_page(
        self, notebook: Gtk.Notebook, page: Gtk.Widget, position: int
    ) -> None:
        """Refresh exact selection details after the native tab actually switches."""
        GLib.idle_add(self.cb_after_switch)

    def cb_after_switch(self) -> bool:
        """Avoid reading the previous tab during its GTK switch signal."""
        if not self._closed:
            self.cb_selection()
        return False

    def update_actions(self) -> None:
        """Retire stale editor actions and keep original read-only editor safeguards."""
        if self._closed:
            return
        idle = self.same_tree() and self._run is None and not self.uistate.busy
        self.refresh_button.set_sensitive(idle)
        self.cancel_button.set_sensitive(self._run is not None)
        row = self.selected()
        self.open_button.set_sensitive(
            bool(
                idle
                and self._plan is not None
                and self.current(self._plan)
                and row
                and (row["kind"], row["handle"]) in self._plan["signatures"]
            )
        )

    def cb_open(self, *args: Any) -> None:
        """Resolve the captured owner on its original tree before native editing."""
        row = self.selected()
        if (
            not row
            or self._plan is None
            or not self.current(self._plan)
            or self._run
            or self.uistate.busy
        ):
            return
        try:
            record = getattr(self.db, "get_%s_from_handle" % row["kind"])(row["handle"])
            if self.signature(record) != self._plan["signatures"].get(
                (row["kind"], row["handle"])
            ):
                raise HandleError(_("The exact input-finding owner changed."))
            edit_object(self.dbstate, self.uistate, row["kind"].title(), row["handle"])
        except WindowActiveError:
            return
        except Exception:
            self._revision += 1
            self.status.set_text(
                _(
                    "The exact finding owner could not open. Refresh the complete scan before another action."
                )
            )
            self.update_actions()

    def cb_row_activated(
        self,
        tree: Gtk.TreeView,
        path: Gtk.TreePath,
        column: Gtk.TreeViewColumn,
        kind: str,
    ) -> None:
        """Keep keyboard/double-click activation tied to the actual finding row."""
        self.tabs.set_current_page(0 if kind == "person" else 1)
        tree.get_selection().select_path(path)
        self.cb_open()

    def cb_refresh(self, *args: Any) -> None:
        """Explicitly refresh the entire native manual-correction inventory."""
        self.start_read()

    def cb_cancel(self, *args: Any) -> None:
        """Retain earlier complete results after cooperative reading cancellation."""
        self.cancel_read()
        self.status.set_text(
            _(
                "Finding reading stopped. Previous complete findings remain; no data was changed."
            )
        )
        self.update_actions()

    def cb_saved(self, *args: Any) -> None:
        """Refresh once after saved Person/Place changes without mixed publication."""
        if self._closed:
            return
        self._revision += 1
        self.cancel_read()
        self.status.set_text(
            _(
                "Saved data changed; reading a complete replacement to show remaining, resolved and new findings."
            )
        )
        if not self._scheduled:
            self._scheduled = GLib.idle_add(self.cb_scheduled_read)
        self.update_actions()

    def cb_scheduled_read(self) -> bool:
        """Coalesce saved-record notifications into one fresh complete read."""
        self._scheduled = 0
        if not self._closed:
            self.start_read()
        return False

    def cb_tree_changed(self, *args: Any) -> None:
        """Retire old-tree editor routes and erase all private finding values."""
        if not self._closed:
            self._retired = True
            self.close()

    def cb_help(self, *args: Any) -> None:
        """Retain the original native manual section."""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def cancel_read(self) -> None:
        """Release staged fields and pending callbacks without record changes."""
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        reader = self._reader
        self._reader = None
        self._run = None
        if reader is not None and not getattr(reader, "gi_running", False):
            reader.close()

    def close(self, *args: Any) -> bool:
        """Disconnect observers and erase captured values and resolution history."""
        if self._closed:
            return True
        self._closed = True
        self.cancel_read()
        if self._scheduled:
            GLib.source_remove(self._scheduled)
            self._scheduled = 0
        for owner, token in self._handlers:
            owner.disconnect(token)
        self._handlers.clear()
        for model in self.models.values():
            model.clear()
        self.detail.get_buffer().set_text("")
        self._plan = None
        ManagedWindow.close(self, *args)
        return True


# -------------------------------------------------------------------------
# RemoveSpacesOptions
# -------------------------------------------------------------------------
class RemoveSpacesOptions(tool.ToolOptions):
    """Retain the original registered native manual-correction options."""

    def __init__(self, name: str, person_id: Any = None) -> None:
        """Initialise the existing tool options without batch-warning semantics."""
        tool.ToolOptions.__init__(self, name, person_id)
