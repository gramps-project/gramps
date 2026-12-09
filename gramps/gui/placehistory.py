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
"""View-local, date-aware browsing of every recorded enclosing-place path."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
import logging
from time import monotonic
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as date_displayer
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError
from gramps.gen.lib import Date
from gramps.gen.types import AnyHandle, PlaceHandle
from gramps.gui.widgets.dateentry import DateEntry

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


def date_from_state(value: Any) -> Date | None:
    """Restore a copied native viewing date without editing any recorded date."""
    if value is None:
        return None
    date = Date()
    date.unserialize(deepcopy(value))
    return date


def date_applicability(recorded: Date, context: Date | None) -> bool | None:
    """Use native place-date matching, keeping unmatchable dates indeterminate."""
    if context is None or recorded.is_empty():
        return True
    if not recorded.is_valid() or recorded.get_modifier() == Date.MOD_ABOUT:
        return None
    return context.match_exact(recorded)


def history_label(text: str) -> Gtk.Label:
    """Render selectable historical context with literal wrapping."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(30)
    label.set_selectable(True)
    return label


# -------------------------------------------------------------------------
# PlaceViewingDate
# -------------------------------------------------------------------------
class PlaceViewingDate(Gtk.Box):
    """Share explicit view-local date controls across native Place surfaces."""

    def __init__(
        self,
        manager: Any,
        is_current: Callable[[], bool],
        apply_date: Callable[[Date | None], str],
        state: dict[str, Any] | None = None,
        default_label: str | None = None,
        dated_label: str | None = None,
    ) -> None:
        """Keep native date input separate from an explicitly applied display context."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.is_current = is_current
        self.apply_date = apply_date
        self.default_label = default_label or _(
            "Stored hierarchy with native default names and display settings."
        )
        self.dated_label = dated_label or _(
            "Stored hierarchy with historical names at %s. Native date matching uses the date's start anchor; inspect Hierarchy for all dated paths."
        )
        self.live = True
        self.date = date_from_state((state or {}).get("date"))
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_column_spacing(6)
        controls.set_row_spacing(4)
        self.enabled = Gtk.CheckButton(label=_("Use viewing date"))
        controls.add(self.enabled)
        self.entry = DateEntry(manager.uistate, [])
        self.entry.entry.get_accessible().set_name(_("Place display viewing date"))
        controls.add(self.entry)
        apply = Gtk.Button(label=_("Apply viewing date"))
        controls.add(apply)
        self.pack_start(controls, False, False, 0)
        self.status = history_label("")
        self.pack_start(self.status, False, False, 0)
        self.enabled.connect("toggled", self.cb_enabled)
        apply.connect("clicked", self.cb_apply)
        self.connect("destroy", self.cb_destroy)
        self.restore_state(state or {})

    def cb_enabled(self, button: Gtk.CheckButton) -> None:
        """Enable date input without rebuilding or applying a draft."""
        self.entry.set_sensitive(button.get_active())

    def show_context(self) -> None:
        """Label the exact applied display context separately from its pending input."""
        self.status.set_text(
            self.dated_label % date_displayer.display(self.date)
            if self.date is not None
            else self.default_label
        )

    def cb_apply(self, button: Gtk.Button) -> None:
        """Apply a native display date only while its originating view is current."""
        if not self.live:
            return
        if not self.is_current():
            self.status.set_text(
                _(
                    "The original view is unavailable or still loading. The previous display is retained."
                )
            )
            return
        context = self.entry.date if self.enabled.get_active() else None
        if context is not None and not HistoricalPlaceBrowser.valid_date(context):
            self.status.set_text(
                _("Enter a valid viewing date. The previous display is retained.")
            )
            return
        try:
            error = self.apply_date(deepcopy(context))
        except Exception as failure:
            LOG.exception("Could not apply native Place viewing date")
            error = _("Could not apply the viewing date: %s") % (
                str(failure) or type(failure).__name__
            )
        if not self.live:
            return
        if error:
            self.status.set_text(error)
        else:
            self.date = deepcopy(context)
            self.show_context()

    def capture_state(self) -> dict[str, Any]:
        """Copy the pending date text and applied native viewing date."""
        return {
            "date": deepcopy(self.date.serialize()) if self.date is not None else None,
            "enabled": self.enabled.get_active(),
            "input": self.entry.get_text(),
        }

    def restore_state(self, state: dict[str, Any]) -> None:
        """Restore display controls without invoking the view's Apply callback."""
        self.date = date_from_state(state.get("date"))
        self.enabled.set_active(state.get("enabled", self.date is not None))
        self.entry.set_text(state.get("input", ""))
        self.cb_enabled(self.enabled)
        self.show_context()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Retire feedback after a native view closes."""
        self.live = False


# -------------------------------------------------------------------------
# HistoricalPlaceBrowser
# -------------------------------------------------------------------------
class HistoricalPlaceBrowser(Gtk.Box):
    """Browse date-context hierarchy alternatives without changing saved places."""

    def __init__(
        self,
        manager: Any,
        database: DbReadBase,
        handle: PlaceHandle,
        links: Callable[[list[tuple[str, AnyHandle]]], Gtk.Widget],
        is_current: Callable[[], bool],
        event_date: Date | None = None,
        state: dict[str, Any] | None = None,
    ) -> None:
        """Keep pending date input separate from the applied historical snapshot."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.manager = manager
        self.database = database
        self.handle = handle
        self.links = links
        self.is_current = is_current
        self.live = True
        self.source = 0
        self.pending: list[tuple[Any, ...]] = []
        self.count = 0
        self.failures = 0
        self.limit = 200
        saved = state or {}
        self.event_date = date_from_state(saved.get("event_date")) or deepcopy(
            event_date
        )
        self.context = date_from_state(saved.get("date"))
        self.applied_mode = saved.get(
            "applied_mode", "event" if self.valid_date(self.event_date) else "all"
        )
        if not saved and self.applied_mode == "event":
            self.context = deepcopy(self.event_date)
        self.expanded = {tuple(path) for path in saved.get("expanded", [()])}
        self.selected = (
            tuple(saved["selected"]) if saved.get("selected") is not None else None
        )
        self.limit = max(200, saved.get("limit", 200))
        self.pack_start(
            history_label(_("Browse historical hierarchy")), False, False, 0
        )
        self.choice = Gtk.ComboBoxText()
        self.choice.append("all", _("All recorded periods"))
        if self.valid_date(self.event_date):
            self.choice.append("event", _("Event date"))
        self.choice.append("custom", _("Choose date"))
        self.choice.get_accessible().set_name(_("Historical hierarchy date context"))
        self.choice.set_active_id(saved.get("mode", self.applied_mode))
        if self.choice.get_active_id() is None:
            self.choice.set_active_id("all")
        self.pack_start(self.choice, False, False, 0)
        self.date_entry = DateEntry(manager.uistate, [])
        self.date_entry.entry.get_accessible().set_name(
            _("Historical hierarchy viewing date")
        )
        self.date_entry.set_text(saved.get("input", ""))
        self.pack_start(self.date_entry, False, False, 0)
        apply = Gtk.Button(label=_("Apply viewing date"))
        apply.connect("clicked", self.cb_apply)
        self.pack_start(apply, False, False, 0)
        self.summary = history_label("")
        self.status = history_label("")
        self.pack_start(self.summary, False, False, 0)
        self.pack_start(self.status, False, False, 0)
        self.model = Gtk.TreeStore(str, str, str, object)
        self.tree = Gtk.TreeView(model=self.model)
        self.tree.get_accessible().set_name(_("Recorded historical enclosure paths"))
        for index, title in enumerate(
            (_("Place and path"), _("Recorded dates and names"))
        ):
            renderer = Gtk.CellRendererText()
            renderer.set_property("wrap-mode", Pango.WrapMode.WORD_CHAR)
            renderer.set_property("wrap-width", 210)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_resizable(True)
            self.tree.append_column(column)
        self.tree.get_selection().connect("changed", self.cb_selection)
        self.tree.connect("row-expanded", self.cb_expanded)
        self.tree.connect("row-collapsed", self.cb_collapsed)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(180)
        scroll.set_max_content_height(380)
        scroll.set_propagate_natural_height(True)
        scroll.add(self.tree)
        self.pack_start(scroll, False, False, 0)
        self.context_links = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.pack_start(self.context_links, False, False, 0)
        self.more = Gtk.Button(label=_("Load more historical paths"))
        self.more.set_sensitive(False)
        self.more.connect("clicked", self.cb_more)
        self.pack_start(self.more, False, False, 0)
        self.connect("destroy", self.cb_destroy)
        self.choice.connect("changed", self.cb_mode)
        self.cb_mode(self.choice)
        self.start()

    @staticmethod
    def valid_date(date: Date | None) -> bool:
        """Require a native sortable date while allowing recorded partial precision."""
        return date is not None and date.is_valid() and bool(date.sortval)

    def current(self) -> bool:
        """Reject delayed reads after the captured tree or owner has changed."""
        return (
            self.live
            and self.manager.dbstate.db is self.database
            and self.database.is_open()
            and self.is_current()
        )

    def cb_mode(self, choice: Gtk.ComboBoxText) -> None:
        """Show native date entry only for the explicit custom viewing choice."""
        self.date_entry.set_sensitive(choice.get_active_id() == "custom")

    def cb_apply(self, button: Gtk.Button) -> None:
        """Apply a viewing context without copying it into a name or enclosure."""
        if not self.current():
            return
        mode = self.choice.get_active_id()
        context = self.event_date if mode == "event" else self.date_entry.date
        if mode != "all" and not self.valid_date(context):
            self.status.set_text(
                _(
                    "Enter a valid viewing date. The previous historical result is retained."
                )
            )
            return
        self.applied_mode = mode
        self.context = None if mode == "all" else deepcopy(context)
        self.expanded = {()}
        self.selected = None
        self.limit = 200
        self.start()

    def start(self) -> None:
        """Replace only this browser's read queue and results for its applied context."""
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        self.pending.clear()
        self.model.clear()
        self.count = 0
        self.failures = 0
        self.more.set_sensitive(False)
        if not self.current():
            self.status.set_text(
                _("The original place or family tree is no longer current.")
            )
            return
        self.summary.set_text(
            _(
                "All recorded periods; the alternatives shown need not have existed at the same time."
            )
            if self.context is None
            else _(
                "Viewing context: %s. Native place matching uses this date's start anchor; it does not evaluate every day of a period. Undated details remain visible and indeterminate dates are labelled."
            )
            % date_displayer.display(self.context)
        )
        self.status.set_text(_("Loading historical paths…"))
        self.pending.append((self.handle, None, (), frozenset(), "", False))
        self.source = GLib.idle_add(self.cb_batch)

    def append_row(
        self,
        parent: Any,
        title: str,
        detail: str,
        handle: PlaceHandle | str,
        path: tuple[Any, ...],
    ) -> Any:
        """Retain each enclosure occurrence independently of repeated handles."""
        node = self.model.append(parent, (title, detail, handle, path))
        if parent is not None:
            identity = self.model.get_value(parent, 3)
            if identity in self.expanded:
                self.tree.expand_row(self.model.get_path(parent), False)
        if path == self.selected:
            self.tree.get_selection().select_iter(node)
        return node

    def load_node(self, item: tuple[Any, ...]) -> None:
        """Expand one stored occurrence, with path-local cycle and missing-record handling."""
        handle, parent, path, visited, edge_date, indeterminate = item
        if handle in visited:
            self.append_row(
                parent, _("Cycle stops here: %s") % handle, edge_date, "", path
            )
            return
        try:
            place = self.database.get_place_from_handle(handle)
        except HandleError:
            place = None
        if place is None:
            self.append_row(
                parent,
                _("Enclosing place unavailable: %s") % handle,
                edge_date,
                "",
                path,
            )
            return
        details = [edge_date] if edge_date else []
        if indeterminate:
            details.append(
                _("This path's applicability to the viewing date is indeterminate.")
            )
        names = 0
        for name in [place.get_name(), *place.get_alternative_names()]:
            date = name.get_date_object()
            applicable = date_applicability(date, self.context)
            if applicable is False:
                continue
            names += 1
            annotation = (
                date_displayer.display(date)
                if not date.is_empty()
                else _("No date recorded")
            )
            if applicable is None:
                annotation += " · " + _("Date applicability indeterminate")
            details.append(
                _("%(name)s · %(language)s · %(date)s")
                % {
                    "name": name.get_value(),
                    "language": name.get_language() or _("Language not recorded"),
                    "date": annotation,
                }
            )
        if not names:
            details.append(_("No recorded names match this viewing context."))
        title = "%s [%s]" % (
            place.get_name().get_value() or place.get_title(),
            place.get_gramps_id(),
        )
        node = self.append_row(parent, title, "\n".join(details), handle, path)
        candidates = []
        references = place.get_placeref_list()
        for index, reference in enumerate(references):
            date = reference.get_date_object()
            applicable = date_applicability(date, self.context)
            if applicable is False:
                continue
            caption = _("Enclosure %d") % (index + 1)
            caption += " · " + (
                date_displayer.display(date)
                if not date.is_empty()
                else _("No date recorded")
            )
            candidates.append(
                (
                    reference.get_reference_handle(),
                    node,
                    (
                        *path,
                        (
                            index,
                            reference.get_reference_handle(),
                            repr(reference.serialize()),
                        ),
                    ),
                    visited | {handle},
                    caption,
                    indeterminate or applicable is None,
                )
            )
        self.pending.extend(reversed(candidates))
        if not candidates:
            ending = (
                _("No enclosing places recorded.")
                if not references
                else _("No enclosures match this viewing context.")
            )
            self.model.set_value(node, 1, "\n".join([*details, ending]))

    def cb_batch(self) -> bool:
        """Read bounded path batches and retain explicit continuation for large hierarchies."""
        if not self.current():
            self.source = 0
            self.pending.clear()
            self.more.set_sensitive(False)
            if self.live:
                self.status.set_text(
                    _("The original place or family tree is no longer current.")
                )
            return False
        deadline = monotonic() + 0.008
        operations = 0
        while (
            self.pending
            and self.count < self.limit
            and operations < 40
            and monotonic() < deadline
        ):
            item = self.pending.pop()
            try:
                self.load_node(item)
            except Exception as error:
                LOG.exception("Could not read historical place path")
                self.failures += 1
                handle, parent, path, _visited, _date, _indeterminate = item
                self.append_row(
                    parent,
                    _("Place path could not be read: %s") % handle,
                    str(error) or type(error).__name__,
                    "",
                    path,
                )
            self.count += 1
            operations += 1
        if self.pending and self.count < self.limit:
            return True
        self.source = 0
        self.more.set_sensitive(bool(self.pending))
        message = (
            ngettext(
                "%d place occurrence shown.", "%d place occurrences shown.", self.count
            )
            % self.count
        )
        if self.pending:
            message += " " + _("More paths remain. Load more to continue.")
        if self.failures:
            message += " " + (
                _("Results are incomplete; path read failures: %d.") % self.failures
            )
        self.status.set_text(message)
        return False

    def cb_more(self, button: Gtk.Button) -> None:
        """Continue the existing path stack without rebuilding readable rows."""
        if self.source or not self.pending or not self.current():
            return
        self.limit += 200
        button.set_sensitive(False)
        self.source = GLib.idle_add(self.cb_batch)

    def cb_expanded(self, tree: Gtk.TreeView, node: Any, path: Gtk.TreePath) -> None:
        """Retain expanded occurrence paths through refreshes and task switches."""
        self.expanded.add(self.model.get_value(node, 3))

    def cb_collapsed(self, tree: Gtk.TreeView, node: Any, path: Gtk.TreePath) -> None:
        """Retain explicit collapse without collapsing independent alternatives."""
        self.expanded.discard(self.model.get_value(node, 3))

    def cb_selection(self, selection: Gtk.TreeSelection) -> None:
        """Offer native navigation only for this captured path's available place."""
        for child in self.context_links.get_children():
            child.destroy()
        model, node = selection.get_selected()
        if node is None or not self.current():
            return
        self.selected = model.get_value(node, 3)
        handle = model.get_value(node, 2)
        if handle:
            self.context_links.pack_start(
                self.links([("Place", handle)]), False, False, 0
            )
            self.context_links.show_all()

    def capture_state(self) -> dict[str, Any]:
        """Copy only view state and native dates for the originating Place task."""
        return deepcopy(
            {
                "mode": self.choice.get_active_id(),
                "input": self.date_entry.get_text(),
                "applied_mode": self.applied_mode,
                "date": self.context.serialize() if self.context is not None else None,
                "event_date": (
                    self.event_date.serialize() if self.event_date is not None else None
                ),
                "expanded": list(self.expanded),
                "selected": self.selected,
                "limit": self.limit,
            }
        )

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Stop pending original-tree reads before the owning inspector is rebuilt."""
        self.live = False
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        self.pending.clear()
