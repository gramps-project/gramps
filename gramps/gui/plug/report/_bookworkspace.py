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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Presentation of the native book catalogue and ordered section instances."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


def move_widget(widget: Gtk.Widget, destination: Gtk.Container) -> None:
    """Reparent the same native control, retaining callbacks and accessibility."""
    parent = widget.get_parent()
    if parent is not None:
        parent.remove(widget)
    destination.add(widget)


def action_label(button: Gtk.Button, caption: str) -> None:
    """Give an existing image button a readable label without replacing it."""
    image = button.get_child()
    if isinstance(image, Gtk.Image):
        button.remove(image)
        button.set_image(image)
    button.set_label(caption)
    button.set_use_underline(True)
    button.set_always_show_image(True)
    button.set_tooltip_text(caption.replace("_", ""))


def action_flow() -> Gtk.FlowBox:
    """Keep labelled actions reachable when the native window becomes narrow."""
    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.set_min_children_per_line(1)
    flow.set_max_children_per_line(4)
    flow.set_row_spacing(4)
    flow.set_column_spacing(4)
    flow.get_style_context().add_class("gramps-chart-toolbar")
    return flow


# -------------------------------------------------------------------------
# BookWorkspace
# -------------------------------------------------------------------------
class BookWorkspace:
    """Search metadata while leaving native book instances and actions intact."""

    def __init__(self, selector: Any) -> None:
        """Reuse the native models, controls, settings and generation workflow."""
        self.selector = selector
        self.layout_source = 0
        self.closed = False
        self.filtering = False
        self.selected_available: str | None = None
        self.connections: list[tuple[Any, int]] = []
        self.section_guidance: Gtk.Label | None = None
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(_("Search book reports…"))
        self.search.get_accessible().set_name(_("Search available book reports"))
        self.search.connect("search-changed", self.cb_search)
        self.search.connect("activate", self.cb_focus_catalogue)
        self.available_count = Gtk.Label(xalign=0)
        self.section_count = Gtk.Label(xalign=0)
        self.empty = Gtk.Label(label=_("No book reports match this search."), xalign=0)
        self.empty.set_line_wrap(True)
        self.empty.set_no_show_all(True)

        xml = selector.xml
        main = xml.get_object("vbox3")
        main.set_margin_start(12)
        main.set_margin_end(12)
        body = xml.get_object("hbox8")
        body_parent = body.get_parent()
        self.content = Gtk.ScrolledWindow()
        self.content.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        move_widget(body, self.content)
        body_parent.pack_start(self.content, True, True, 0)
        body_parent.reorder_child(self.content, 0)
        self.columns = Gtk.Box(spacing=16)
        self.columns.set_vexpand(True)
        for ident in ("table1", "table2"):
            table = xml.get_object(ident)
            table.get_parent().remove(table)
        main.pack_start(self.columns, True, True, 6)
        self.catalogue = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.sections = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.columns.pack_start(self.catalogue, True, True, 0)
        self.columns.pack_start(self.sections, True, True, 0)

        for panel, label_id, scroll_id in (
            (self.catalogue, "avail_label", "a_scrolledwindow"),
            (self.sections, "book_label", "b_scrolledwindow"),
        ):
            move_widget(xml.get_object(label_id), panel)
            if panel is self.catalogue:
                panel.pack_start(self.search, False, False, 0)
            else:
                self.section_guidance = Gtk.Label(
                    label=_(
                        "Sections appear in this order. "
                        "Select a section to configure it."
                    ),
                    xalign=0,
                )
                self.section_guidance.set_line_wrap(True)
                panel.pack_start(self.section_guidance, False, False, 0)
            scroller = xml.get_object(scroll_id)
            scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroller.set_min_content_height(160)
            move_widget(scroller, panel)
            panel.set_child_packing(scroller, True, True, 0, Gtk.PackType.START)
        self.catalogue.pack_start(self.available_count, False, False, 0)
        self.catalogue.pack_start(self.empty, False, False, 0)
        self.sections.pack_start(self.section_count, False, False, 0)
        self.buttons = {}
        add_flow, section_flow, saved_flow = action_flow(), action_flow(), action_flow()
        self.catalogue.pack_start(add_flow, False, False, 0)
        self.sections.pack_start(section_flow, False, False, 0)
        for ident, caption, flow in (
            ("button52", _("_Add section"), add_flow),
            ("button53", _("_Remove section"), section_flow),
            ("button54", _("Move _up"), section_flow),
            ("button55", _("Move _down"), section_flow),
            ("button56", _("Section _options…"), section_flow),
            ("button61", _("_Clear book"), saved_flow),
            ("button62", _("_Save book"), saved_flow),
            ("button63", _("_Open book…"), saved_flow),
            ("button64", _("Manage saved _books…"), saved_flow),
        ):
            button = xml.get_object(ident)
            action_label(button, caption)
            move_widget(button, flow)
            self.buttons[ident] = button
        toolbar = xml.get_object("hbox9")
        toolbar.get_parent().remove(toolbar)
        main.pack_start(saved_flow, False, False, 0)
        main.reorder_child(saved_flow, 2)
        rail = xml.get_object("vbox7")
        rail.get_parent().remove(rail)
        action_label(xml.get_object("button13"), _("_Generate book…"))
        selector.avail_tree.get_accessible().set_name(_("Available book reports"))
        selector.book_tree.get_accessible().set_name(_("Ordered book sections"))
        renderer = Gtk.CellRendererText()
        numbering = Gtk.TreeViewColumn(_("Section"), renderer)
        numbering.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        numbering.set_fixed_width(65)
        numbering.set_cell_data_func(renderer, self.cb_section_number)
        selector.book_tree.insert_column(numbering, 0)
        for model in (selector.avail_model, selector.book_model):
            self.connections.append(
                (model.selection, model.selection.connect("changed", self.cb_selection))
            )
        for signal in ("row-inserted", "row-deleted", "rows-reordered"):
            model = selector.book_model.model
            self.connections.append((model, model.connect(signal, self.cb_selection)))
        self.content.connect("size-allocate", self.cb_size_allocate)
        selector.window.connect("destroy", self.cb_destroy)
        self.columns.show_all()
        self.content.show_all()
        saved_flow.show_all()
        self.cb_search(self.search)
        xml.get_object("title").select_region(0, 0)
        self.search.grab_focus()

    def cb_search(self, search: Gtk.SearchEntry) -> None:
        """Filter cached metadata in the existing model; never construct reports."""
        if self.closed:
            return
        selector = self.selector
        model, selected = selector.avail_model.get_selected()
        if selected is not None:
            self.selected_available = model.get_value(selected, 2)
        terms = search.get_text().casefold().split()
        self.filtering = True
        try:
            selector.avail_model.clear()
            chosen = None
            first = None
            for data, metadata in selector.available_reports:
                if all(term in metadata for term in terms):
                    row = selector.avail_model.add(list(data))
                    if first is None:
                        first = row
                    if data[2] == self.selected_available:
                        chosen = row
            if chosen is None:
                chosen = first
            if chosen is not None:
                selector.avail_model.selection.select_iter(chosen)
        finally:
            self.filtering = False
        count = len(selector.avail_model.model)
        self.available_count.set_text(
            ngettext("%(count)d report available", "%(count)d reports available", count)
            % {"count": count}
        )
        self.empty.set_visible(count == 0)
        self.cb_selection()

    def cb_focus_catalogue(self, search: Gtk.SearchEntry) -> None:
        """Apply the latest query, then focus results without adding a report."""
        if self.closed:
            return
        self.cb_search(search)
        if len(self.selector.avail_model.model):
            self.selector.avail_tree.grab_focus()
        else:
            search.grab_focus()

    def cb_selection(self, *args: Any) -> None:
        """Describe current ordering and disable only unavailable native actions."""
        if self.filtering or self.closed:
            return
        selector = self.selector
        count = len(selector.book_model.model)
        row = selector.book_model.get_selected_row()
        self.section_count.set_text(
            ngettext("%d section", "%d sections", count) % count
        )
        if self.section_guidance is not None:
            self.section_guidance.set_text(
                _(
                    "Choose an available report and select Add section to start this book."
                )
                if count == 0
                else _(
                    "Sections appear in this order. "
                    "Select a section to configure it."
                )
            )
        selected = row >= 0
        for ident, sensitive in (
            ("button52", selector.avail_model.get_selected()[1] is not None),
            ("button53", selected),
            ("button54", row > 0),
            ("button55", selected and row + 1 < count),
            ("button56", selected),
            ("button61", bool(count)),
            ("button62", bool(count)),
        ):
            self.buttons[ident].set_sensitive(sensitive)
        selector.xml.get_object("button13").set_sensitive(bool(count))

    def cb_section_number(
        self,
        column: Gtk.TreeViewColumn,
        renderer: Gtk.CellRendererText,
        model: Gtk.TreeModel,
        row: Gtk.TreeIter,
        data: Any = None,
    ) -> None:
        """Number the display without sorting or changing the native row schema."""
        renderer.set_property("text", str(model.get_path(row).get_indices()[0] + 1))

    def cb_size_allocate(self, widget: Gtk.Widget, allocation: Gdk.Rectangle) -> None:
        """Defer orientation changes until GTK has finished allocating children."""
        orientation = (
            Gtk.Orientation.VERTICAL
            if allocation.width < 1050
            else Gtk.Orientation.HORIZONTAL
        )
        if orientation != self.columns.get_orientation() and not self.layout_source:
            self.layout_source = GLib.idle_add(self.cb_layout)

    def cb_layout(self) -> bool:
        """Use the latest window width rather than a stale queued allocation."""
        self.layout_source = 0
        if not self.closed:
            width = self.content.get_allocated_width()
            self.columns.set_orientation(
                Gtk.Orientation.VERTICAL if width < 1050 else Gtk.Orientation.HORIZONTAL
            )
        return False

    def cb_destroy(self, window: Gtk.Widget) -> None:
        """Cancel queued layout and release model observers when closing."""
        self.closed = True
        if self.layout_source:
            GLib.source_remove(self.layout_source)
            self.layout_source = 0
        for owner, signal in self.connections:
            owner.disconnect(signal)
        self.connections.clear()
