# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011       Nick Hall
# Copyright (C) 2011       Tim G L Lyons
# Copyright (C) 2024-2025  Steve Youngs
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

"""Retain complete native backlink-owner readings and exact typed actions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Iterator
from copy import deepcopy
import logging
import pickle
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib.datebase import DateBase
from gramps.gen.types import PrimaryObjectHandle
from gramps.gen.datehandler import displayer
from gramps.gen.utils.db import navigation_label
from gramps.gui.clipboard import obj2icon, obj2target
from gramps.gui.ddtargets import DdTargets
from gramps.gui.listmodel import ListModel
from gramps.gui.utils import edit_object
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# Backlinks
# -------------------------------------------------------------------------
class Backlinks(ReferenceGramplet):
    """Show exactly the owners returned by the native backlink index."""

    edit_label = _("Edit referencing record")
    observed_kinds = (
        "person",
        "family",
        "source",
        "citation",
        "event",
        "media",
        "place",
        "repository",
        "note",
        "dnatest",
        "dnamatch",
    )
    __obj2target = {
        "Person": DdTargets.PERSON_LINK,
        "Family": DdTargets.FAMILY_LINK,
        "Event": DdTargets.EVENT,
        "Citation": DdTargets.CITATION_LINK,
        "Source": DdTargets.SOURCE_LINK,
        "Place": DdTargets.PLACE_LINK,
        "Repository": DdTargets.REPO_LINK,
        "Media": DdTargets.MEDIAOBJ,
        "Note": DdTargets.NOTE_LINK,
        "DNATest": DdTargets.DNATEST_LINK,
    }

    def __init__(self, classname: str, gui: Any, nav_group: int = 0) -> None:
        """Keep the existing root-type constructor and nine native registrations."""
        self.__classname = classname
        self.root_kind = classname
        self.date_column: Gtk.TreeViewColumn | None = None
        self._drag_entry: dict[str, Any] | None = None
        super().__init__(gui, nav_group)

    def build_gui(self) -> PersistentTreeView:
        """Keep original Type/Name/Date columns and native typed drag sources."""
        self.top = PersistentTreeView(self.uistate, __name__)
        self.top.connect_after("drag-begin", self.drag_begin)
        self.top.connect("drag-data-get", self.drag_data_get)
        self.top.connect("drag-end", self.cb_drag_end)
        titles = [
            (_("Type"), 1, 100),
            (_("Name"), 2, 100),
            (_("Date"), 4, 200),
            ("date_sort_value", 4, 1),
            ("", 5, 1),
            ("", 6, 1),
        ]
        self.model = ListModel(
            self.top,
            titles,
            middle_click=self.cb_middle_click,
            right_click=self.cb_right_click,
        )
        self.date_column = self.top.get_column(2)
        self.date_column.set_visible(False)
        self.date_column.set_sort_column_id(3)
        self.top.get_column(1).set_expand(True)
        self.top.get_column(3).set_visible(False)
        return self.top

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Stage complete native owner discovery in backend order without deduplication."""
        run["have_dates"] = False
        if root is None:
            return
        occurrences: dict[tuple[str, PrimaryObjectHandle], int] = {}
        reader = iter(run["db"].find_backlink_handles(run["root"]))
        try:
            for kind, handle in reader:
                pair = kind, handle
                occurrence = occurrences.get(pair, 0)
                occurrences[pair] = occurrence + 1
                record = self.record(self.db, kind, handle)
                signature = deepcopy(record.serialize()) if record is not None else None
                if record is None:
                    name = _("Unavailable %(type)s (%(handle)s)") % {
                        "type": _(kind),
                        "handle": handle,
                    }
                    owner_identity = name
                else:
                    database = self.db if self.db is not None else run["db"]
                    name = navigation_label(database, kind, record)[0] or ""
                    owner_identity = self.identity(self.db, kind, record)
                if isinstance(record, DateBase):
                    date_object = record.get_date_object()
                    date = displayer.display(date_object)
                    date_sort = "%09d" % date_object.get_sort_value()
                    run["have_dates"] = True
                else:
                    date = date_sort = ""
                owner = {
                    "kind": kind,
                    "handle": handle,
                    "occurrence": occurrence,
                    "signature": signature,
                    "label": owner_identity,
                }
                entry = {
                    "kind": kind,
                    "handle": handle,
                    "owner": owner,
                    "record_signature": signature,
                    "target": signature,
                    "key": (kind, handle, occurrence),
                }
                entry["detail"] = _(
                    "Root: %(root)s\nRoot type: %(root_type)s\nRoot handle: %(root_handle)s\n"
                    "Referencing owner: %(owner)s\nOwner type: %(type)s\nOwner handle: %(handle)s\n"
                    "Backend occurrence for this owner: %(occurrence)d\n"
                    "The native backlink index identifies referencing owners. It does not enumerate "
                    "individual fields or repeated secondary references within that owner. "
                    "Open the native owner editor to inspect its actual recorded links."
                ) % {
                    "root": run["root_label"],
                    "root_type": _(self.root_kind),
                    "root_handle": run["root"],
                    "owner": owner_identity,
                    "type": _(kind),
                    "handle": handle,
                    "occurrence": occurrence + 1,
                }
                self.append_row(
                    run, [_(kind), name, date, date_sort, handle, kind], entry
                )
                yield None
        finally:
            close = getattr(reader, "close", None)
            if close is not None:
                close()

    def selection_signature(self, entry: dict[str, Any]) -> Any:
        """Restore only an unchanged exact native backlink-owner occurrence."""
        return entry["record_signature"]

    def publish_content(self, run: dict[str, Any]) -> None:
        """Show the original Date column only after complete dated-owner discovery."""
        if self.date_column is not None:
            self.date_column.set_visible(run["have_dates"])

    def get_has_data(self, active: Any) -> bool:
        """Retain native inactive-instance visibility without collecting all owners."""
        if active is None:
            return False
        reader = iter(self.dbstate.db.find_backlink_handles(active.handle))
        try:
            return next(reader, None) is not None
        finally:
            close = getattr(reader, "close", None)
            if close is not None:
                close()

    def cb_selection(self, *args: Any) -> None:
        """Offer native drag types only for an exact live captured owner."""
        super().cb_selection(*args)
        if self._publishing:
            return
        entry = self.selected()
        target = (
            self.__obj2target.get(entry["kind"])
            if entry is not None
            and self.current(entry["snapshot"])
            and entry["record_signature"] is not None
            else None
        )
        if target is not None:
            self.tree.drag_source_set(
                Gdk.ModifierType.BUTTON1_MASK, [target.target()], Gdk.DragAction.COPY
            )
        else:
            self.tree.drag_source_unset()

    def selection_changed(self, selection: Gtk.TreeSelection) -> None:
        """Keep the original native selection callback entry point."""
        self.cb_selection(selection)

    def drag_begin(self, widget: Gtk.Widget, drag_context: Gdk.DragContext) -> None:
        """Capture the starting owner before any later selection or saved change."""
        self._drag_entry = None
        entry = self.selected()
        if entry is None or self.__obj2target.get(entry["kind"]) is None:
            return
        try:
            if self.fresh_owner(entry["snapshot"], entry["owner"]) is None:
                return
        except Exception:
            LOG.warning("Could not resolve native backlink drag owner")
            self.status.set_text(
                _(
                    "The referencing record could not be resolved. Refresh before dragging."
                )
            )
            return
        self._drag_entry = entry
        icon = obj2icon(entry["kind"].lower())
        if icon is not None:
            Gtk.drag_set_icon_name(drag_context, icon, 0, 0)

    def drag_data_get(
        self,
        widget: Gtk.Widget,
        context: Gdk.DragContext,
        sel_data: Gtk.SelectionData,
        info: int,
        time: int,
    ) -> None:
        """Emit only the original drag-start owner's native payload and atom."""
        entry = self._drag_entry
        if entry is None:
            return
        try:
            if self.fresh_owner(entry["snapshot"], entry["owner"]) is None:
                return
            target = obj2target(entry["kind"])
            expected = self.__obj2target.get(entry["kind"])
            if target is None or expected is None or sel_data.get_target() != target:
                return
            data = (target.name(), id(self), entry["handle"], 0)
            sel_data.set(target, 8, pickle.dumps(data))
        except Exception:
            LOG.warning("Could not prepare captured native backlink drag data")
            self.status.set_text(
                _(
                    "The native drag could not finish. No replacement record was supplied."
                )
            )

    def cb_drag_end(self, widget: Gtk.Widget, context: Gdk.DragContext) -> None:
        """Retire the drag-start payload when its original native gesture ends."""
        self._drag_entry = None

    def retire_content(self) -> None:
        """Clear typed drag ownership and conditional date visibility on tree retirement."""
        self._drag_entry = None
        if hasattr(self, "tree"):
            self.tree.drag_source_unset()
        if self.date_column is not None:
            self.date_column.set_visible(False)

    def run_action(
        self,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        owner_target: dict[str, Any] | None = None,
    ) -> None:
        """Keep navigation available for read-only trees with fresh exact ownership."""
        if operation != "active":
            super().run_action(snapshot, entry, operation, owner_target)
            return
        if entry is None:
            return
        try:
            if self.fresh_owner(snapshot, entry["owner"]) is not None:
                self.uistate.set_active(entry["handle"], entry["kind"])
        except Exception:
            LOG.warning("Could not navigate to captured native backlink owner")
            self.status.set_text(
                _(
                    "The referencing record could not be opened. Refresh the complete reading."
                )
            )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Open the native editor for the actual owner type, including DNA owners."""
        if operation in ("record", "owner") and entry is not None:
            edit_object(self.dbstate, self.uistate, entry["kind"], entry["handle"])
            return ""
        return super().dispatch(manager, snapshot, entry, operation, target)

    def build_menu(self) -> Gtk.Menu:
        """Preserve exact Edit/Make Active without presenting a nested-reference inventory."""
        if self._menu is not None:
            self._menu.destroy()
        menu = Gtk.Menu()
        self._menu = menu
        entry = self.selected()
        if entry is not None:
            snapshot = entry["snapshot"]
            manager = self.uistate.viewmanager
            readable = bool(
                self.current(snapshot) and entry["record_signature"] is not None
            )
            self.menu_item(
                menu,
                _("Edit referencing record"),
                snapshot,
                entry,
                "record",
                readable and manager is not None and manager.hpane.get_sensitive(),
            )
            self.menu_item(
                menu,
                _("Make Active %s") % _(entry["kind"]),
                snapshot,
                entry,
                "active",
                readable,
            )
        menu.show_all()
        return menu

    def cb_double_click(self, treeview: Gtk.TreeView) -> None:
        """Retain the original exact native owner editing gesture."""
        self.cb_edit()

    def cb_middle_click(self, treeview: Gtk.TreeView, event: Any) -> None:
        """Select the pointed owner and retain original Make Active navigation."""
        hit = treeview.get_path_at_pos(int(event.x), int(event.y))
        if hit is None:
            return
        treeview.get_selection().select_path(hit[0])
        entry = self.selected()
        if entry is not None:
            self.run_action(entry["snapshot"], entry, "active")


# -------------------------------------------------------------------------
# PersonBacklinks
# -------------------------------------------------------------------------
class PersonBacklinks(Backlinks):
    """Retain the original Person References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Person", gui, nav_group)


# -------------------------------------------------------------------------
# EventBacklinks
# -------------------------------------------------------------------------
class EventBacklinks(Backlinks):
    """Retain the original Event References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Event", gui, nav_group)


# -------------------------------------------------------------------------
# FamilyBacklinks
# -------------------------------------------------------------------------
class FamilyBacklinks(Backlinks):
    """Retain the original Family References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Family", gui, nav_group)


# -------------------------------------------------------------------------
# PlaceBacklinks
# -------------------------------------------------------------------------
class PlaceBacklinks(Backlinks):
    """Retain the original Place References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Place", gui, nav_group)


# -------------------------------------------------------------------------
# SourceBacklinks
# -------------------------------------------------------------------------
class SourceBacklinks(Backlinks):
    """Retain the original Source References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Source", gui, nav_group)


# -------------------------------------------------------------------------
# CitationBacklinks
# -------------------------------------------------------------------------
class CitationBacklinks(Backlinks):
    """Retain the original Citation References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Citation", gui, nav_group)


# -------------------------------------------------------------------------
# RepositoryBacklinks
# -------------------------------------------------------------------------
class RepositoryBacklinks(Backlinks):
    """Retain the original Repository References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Repository", gui, nav_group)


# -------------------------------------------------------------------------
# MediaBacklinks
# -------------------------------------------------------------------------
class MediaBacklinks(Backlinks):
    """Retain the original Media References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Media", gui, nav_group)


# -------------------------------------------------------------------------
# NoteBacklinks
# -------------------------------------------------------------------------
class NoteBacklinks(Backlinks):
    """Retain the original Note References registration."""

    def __init__(self, gui: Any, nav_group: int = 0) -> None:
        """Bind the native root type before Gramplet initialisation."""
        super().__init__("Note", gui, nav_group)
