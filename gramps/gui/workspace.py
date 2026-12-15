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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""Native workspace presentation and discovery of existing menu commands."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from dataclasses import dataclass, field
from functools import lru_cache
import logging
from pathlib import Path
from typing import Any, Callable, Literal

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Atk, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import DATA_DIR, IMAGE_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.errors import HandleError
from gramps.gen.lib import Person
from gramps.gen.constfunc import is_quartz
from gramps.gen.utils.db import navigation_label
from gramps.gen.display.name import displayer as name_displayer
from gramps.gui.taskstate import TaskDraft, TaskDraftContext, TaskDraftRegistry

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)

PALETTES = {
    1: ("#f3f5f0", "#ffffff", "#162e2b", "#155344", "#ffffff"),
    2: ("#101c20", "#1a2c2f", "#eff8f3", "#8fd3df", "#0d2923"),
    3: ("#ffffff", "#ffffff", "#000000", "#003b7a", "#ffffff"),
    4: ("#000000", "#000000", "#ffffff", "#ffe375", "#000000"),
}

FAMILY_TREE_LAYOUTS = {
    "horizontal": _("Horizontal · ancestors right"),
    "left": _("Horizontal · ancestors left"),
    "down": _("Vertical · ancestors below"),
    "vertical": _("Vertical · ancestors above"),
    "fan": _("Ancestor fan"),
    "list": _("Relationship list"),
}


def workspace_icon(name: str, size: int = 24) -> Gtk.Image:
    """Render the shared outline icons with the current native text colour."""
    image = Gtk.Image()
    image.set_size_request(size, size)
    image.connect("style-updated", cb_icon_style, name, size)
    cb_icon_style(image, name, size)
    return image


@lru_cache(maxsize=64)
def _workspace_svg(image_dir: str, name: str) -> str:
    """Cache static outline SVG markup by directory and icon name."""
    return (Path(image_dir) / ("gramps-workspace-" + name + ".svg")).read_text(
        encoding="utf-8"
    )


@lru_cache(maxsize=256)
def _workspace_icon_pixbuf(
    image_dir: str, name: str, size: int, colour: str
) -> GdkPixbuf.Pixbuf | None:
    """Render and cache a themed outline icon pixbuf by colour and size."""
    try:
        source = _workspace_svg(image_dir, name)
        data = source.replace("#2e3436", colour).encode("utf-8")
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
        try:
            return GdkPixbuf.Pixbuf.new_from_stream_at_scale(
                stream, size, size, True, None
            )
        finally:
            stream.close(None)
    except (OSError, GLib.Error):
        return None


def cb_icon_style(image: Gtk.Image, name: str, size: int) -> None:
    """Keep outline strokes visible in selected, dark and high-contrast states."""
    colour = image.get_style_context().get_color(image.get_state_flags()).to_string()
    key = (str(IMAGE_DIR), name, size, colour)
    if getattr(image, "_gramps_icon_key", None) == key:
        return
    pixbuf = _workspace_icon_pixbuf(*key)
    if pixbuf is not None:
        image.set_from_pixbuf(pixbuf)
    else:
        image.set_from_icon_name(name, Gtk.IconSize.LARGE_TOOLBAR)
    setattr(image, "_gramps_icon_key", key)


def palette_css(palette: int) -> bytes:
    """Return optional native palette colours, leaving system mode untouched."""
    if palette not in PALETTES:
        return b""
    names = ("background", "surface", "text", "accent", "selected_text")
    return "\n".join(
        f"@define-color workspace_{name} {value};"
        for name, value in zip(names, PALETTES[palette])
    ).encode("utf-8")


def workspace_label(text: str, style: str, limit: int = 30) -> Gtk.Label:
    """Keep long names and translations available without forcing a wider window."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_max_width_chars(limit)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_tooltip_text(text)
    label.get_style_context().add_class(style)
    return label


def workspace_card(title: str, detail: str, icon: str) -> Gtk.Button:
    """Present an action and its live context as one keyboard target."""
    button = Gtk.Button()
    button.get_style_context().add_class("gramps-action-card")
    content = Gtk.Box(spacing=12)
    image = workspace_icon(icon, 24)
    image.get_style_context().add_class("gramps-card-icon")
    image.set_valign(Gtk.Align.CENTER)
    content.pack_start(image, False, False, 0)
    labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    labels.pack_start(workspace_label(title, "gramps-card-title"), False, False, 0)
    labels.pack_start(workspace_label(detail, "gramps-card-detail"), False, False, 0)
    content.pack_start(labels, True, True, 0)
    button.add(content)
    description = _("%(title)s · %(detail)s") % {"title": title, "detail": detail}
    button.get_accessible().set_name(description)
    button.set_tooltip_text(description)
    return button


def cb_status_text(label: Gtk.Label, parameter: Any) -> None:
    """Reserve space for a status only while it has something to report."""
    label.set_visible(bool(label.get_text()))


def workspace_status(label: Gtk.Label) -> None:
    """Make non-empty updates available without a permanent blank line."""
    label.set_no_show_all(True)
    label.connect("notify::label", cb_status_text)
    cb_status_text(label, None)


def reveal_workspace_target(
    target: Gtk.Widget, boundary: Gtk.Widget | None = None, margin: int = 0
) -> None:
    """Expose an allocated control in each viewport, working from the inside out."""
    parent = target.get_parent()
    while parent is not None and parent is not boundary:
        if isinstance(parent, Gtk.ScrolledWindow):
            viewport = parent.get_child()
            if isinstance(viewport, Gtk.Viewport):
                content = viewport.get_child()
                coordinates = (
                    target.translate_coordinates(content, 0, 0)
                    if content is not None
                    else None
                )
                if content is not None and coordinates is not None:
                    allocation = content.get_allocation()
                    for start, size, adjustment in (
                        (
                            allocation.x + coordinates[0],
                            target.get_allocated_width(),
                            parent.get_hadjustment(),
                        ),
                        (
                            allocation.y + coordinates[1],
                            target.get_allocated_height(),
                            parent.get_vadjustment(),
                        ),
                    ):
                        extent = adjustment.get_page_size()
                        padding = min(margin, max(0, (extent - size) / 2))
                        adjustment.clamp_page(
                            max(adjustment.get_lower(), start - padding),
                            min(
                                adjustment.get_upper(),
                                start + min(size, extent) + padding,
                            ),
                        )
        parent = parent.get_parent()


def workspace_grid(name: str, columns: int) -> Gtk.FlowBox:
    """Align task cards and wrap as their natural text size changes."""
    grid = Gtk.FlowBox()
    grid.set_selection_mode(Gtk.SelectionMode.NONE)
    grid.set_min_children_per_line(1)
    grid.set_max_children_per_line(columns)
    grid.set_row_spacing(10)
    grid.set_column_spacing(10)
    grid.set_homogeneous(True)
    grid.get_style_context().add_class("gramps-action-grid")
    grid.get_accessible().set_name(name)
    grid.connect("add", cb_card_added)
    return grid


def cb_card_added(grid: Gtk.FlowBox, child: Gtk.Widget) -> None:
    """Keep keyboard focus on the action, not its decorative wrapper."""
    wrapper = child if isinstance(child, Gtk.FlowBoxChild) else child.get_parent()
    if wrapper is not None:
        wrapper.set_can_focus(False)


def _pair_orientation(width: int, threshold: int) -> Gtk.Orientation:
    """Choose the layout using the current text scale and available width."""
    scale = config.get("interface.workspace-text-scale")
    return (
        Gtk.Orientation.HORIZONTAL
        if width * 125 >= threshold * scale
        else Gtk.Orientation.VERTICAL
    )


def cb_workspace_pair(pair: Gtk.Box, allocation: Gdk.Rectangle, threshold: int) -> None:
    """Change orientation outside allocation so GTK measures both children again."""
    if allocation.width <= 1 or pair.get_orientation() == _pair_orientation(
        allocation.width, threshold
    ):
        return

    def cb_reflow() -> bool:
        """Ignore discarded pages and use the most recent allocation."""
        width = pair.get_allocated_width()
        if pair.get_parent() is not None and width > 1:
            pair.set_orientation(_pair_orientation(width, threshold))
        return GLib.SOURCE_REMOVE

    GLib.idle_add(cb_reflow)


def menu_text(text: str) -> str:
    """Remove menu mnemonics while preserving escaped underscores."""
    return text.replace("__", "\0").replace("_", "").replace("\0", "_")


def text_scale_css(scale: int, font_name: str) -> bytes:
    """Scale native control text from the desktop font without changing it."""
    if scale == 100 or not 100 <= scale <= 200:
        return b""
    font = Pango.FontDescription.from_string(font_name)
    size = font.get_size() / Pango.SCALE
    if not size:
        return b""
    unit = "px" if font.get_size_is_absolute() else "pt"
    return (
        ".gramps-workspace, .gramps-managed-window, .gramps-command-palette "
        f"{{ font-size: {size * scale / 100:g}{unit}; }}"
    ).encode("utf-8")


def large_control_css() -> bytes:
    """Increase pointer targets only inside the modern Gramps workspace."""
    scopes = (".gramps-workspace", ".gramps-managed-window", ".gramps-command-palette")
    controls = (
        "button",
        "checkbutton",
        "radiobutton",
        "entry",
        "notebook > header tab",
    )
    selectors = [f"{scope} {control}" for scope in scopes for control in controls]
    selectors.extend(
        (
            ".gramps-workspace-header.gramps-narrow button",
            ".gramps-workspace .gramps-navigation .gramps-view-chooser",
            ".gramps-workspace headerbar.gramps-window-chrome button.titlebutton",
            ".gramps-workspace .gramps-person-workspace .gramps-person-link",
        )
    )
    return (",\n".join(selectors) + " { min-width: 44px; min-height: 44px; }").encode(
        "utf-8"
    )


# -------------------------------------------------------------------------
#
# WorkspaceCommand
#
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class WorkspaceCommand:
    """An existing menu action, including its original typed target."""

    label: str
    path: str
    action: str
    target: GLib.Variant | None

    def matches(self, query: str) -> bool:
        """Match every query word against the command and its menu path."""
        text = (self.path + " " + self.label).casefold()
        return all(word in text for word in query.casefold().split())


@dataclass(frozen=True)
class WorkspaceRoutes:
    """Share only the registered view and layout actions with the window."""

    commands: tuple[WorkspaceCommand, ...]
    actions: Gio.SimpleActionGroup


def menu_commands(
    model: Gio.MenuModel, parents: tuple[str, ...] = ()
) -> list[WorkspaceCommand]:
    """Read the live menu, including commands contributed by add-ons."""
    commands = []
    for index in range(model.get_n_items()):
        label_value = model.get_item_attribute_value(index, "label", None)
        label = menu_text(label_value.get_string()) if label_value else ""
        action_value = model.get_item_attribute_value(index, "action", None)
        if action_value and label:
            commands.append(
                WorkspaceCommand(
                    label,
                    " › ".join(parents),
                    action_value.get_string(),
                    model.get_item_attribute_value(index, "target", None),
                )
            )
        for link_name in ("section", "submenu"):
            child = model.get_item_link(index, link_name)
            if child:
                path = parents + (label,) if label else parents
                commands.extend(menu_commands(child, path))
    return commands


def resolve_action(window: Gtk.ApplicationWindow, name: str) -> Gio.Action | None:
    """Resolve a menu action through its existing window or application owner."""
    prefix, separator, action_name = name.partition(".")
    if not separator:
        return None
    if prefix == "win":
        return window.lookup_action(action_name)
    if prefix == "app":
        application = window.get_application()
        if application is not None:
            return application.lookup_action(action_name)
    return None


def command_accelerators(
    application: Gtk.Application | None, command: WorkspaceCommand
) -> tuple[str, ...]:
    """Read this exact action target's current platform-specific key labels."""
    if application is None:
        return ()
    detailed = Gio.Action.print_detailed_name(command.action, command.target)
    labels = []
    for accelerator in application.get_accels_for_action(detailed):
        key, modifiers = Gtk.accelerator_parse(accelerator)
        if key:
            labels.append(Gtk.accelerator_get_label(key, modifiers))
    return tuple(labels)


def shortcut_commands(window: Gtk.ApplicationWindow) -> list[WorkspaceCommand]:
    """Include registered shortcuts even when an extension has no menu item."""
    application = window.get_application()
    if application is None:
        return []
    model = application.get_menubar()
    commands = {
        Gio.Action.print_detailed_name(command.action, command.target): command
        for command in (menu_commands(model) if model else [])
    }
    workspace_labels = {
        "win.WorkspaceSearch": _("Search people, records and commands"),
        "win.WorkspaceCommands": _("Find a command"),
        "win.WorkspaceViews": _("Switch view or chart"),
        "win.WorkspaceNextRegion": _("Move to the next workspace region"),
        "win.WorkspacePreviousRegion": _("Move to the previous workspace region"),
    }
    result = []
    for detailed in application.list_action_descriptions():
        command = commands.get(detailed)
        if command is None:
            valid, name, target = Gio.Action.parse_detailed_name(detailed)
            if not valid:
                continue
            command = WorkspaceCommand(
                workspace_labels.get(name, name.partition(".")[2] or name),
                _("Other registered commands"),
                name,
                target,
            )
        if command_accelerators(application, command):
            result.append(command)
    return sorted(
        result, key=lambda command: (command.path.casefold(), command.label.casefold())
    )


# -------------------------------------------------------------------------
# KeyboardShortcuts
# -------------------------------------------------------------------------
class KeyboardShortcuts(Gtk.Dialog):
    """A read-only searchable map of this window's registered shortcuts."""

    def __init__(self, window: Gtk.ApplicationWindow) -> None:
        """Read live bindings without invoking commands or changing shortcuts."""
        super().__init__(
            title=_("Keyboard shortcuts"),
            transient_for=window,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner = window
        self.set_default_size(760, 520)
        self.get_style_context().add_class("gramps-managed-window")
        self.add_button(_("Online shortcut reference"), Gtk.ResponseType.HELP)
        self.add_button(_("Close"), Gtk.ResponseType.CLOSE)
        self.set_default_response(Gtk.ResponseType.CLOSE)
        content = self.get_content_area()
        content.set_border_width(16)
        content.set_spacing(12)
        explanation = Gtk.Label(
            label=_(
                "Current application and view shortcuts, including registered add-on commands. Other editors and controls can have their own shortcuts; see the online reference."
            ),
            xalign=0,
        )
        explanation.set_line_wrap(True)
        explanation.set_max_width_chars(70)
        content.pack_start(explanation, False, False, 0)
        controls = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(_("Search commands, sections or keys"))
        self.search.get_accessible().set_name(_("Search keyboard shortcuts"))
        self.search.connect("search-changed", self.cb_search)
        controls.pack_start(self.search, True, True, 0)
        refresh = Gtk.Button(label=_("Refresh"))
        refresh.connect("clicked", self.cb_refresh)
        controls.pack_start(refresh, False, False, 0)
        content.pack_start(controls, False, False, 0)
        self.store = Gtk.ListStore(str, str, str, str)
        self.filtered = self.store.filter_new()
        self.filtered.set_visible_func(self.cb_visible)
        self.sorted = Gtk.TreeModelSort(model=self.filtered)
        self.tree = Gtk.TreeView(model=self.sorted)
        self.tree.get_accessible().set_name(_("Registered keyboard shortcuts"))
        self.tree.set_search_column(0)
        for index, caption in enumerate(
            (_("Command"), _("Section"), _("Shortcut"), _("Availability"))
        ):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(caption, renderer, text=index)
            column.set_resizable(True)
            column.set_sort_column_id(index)
            self.tree.append_column(column)
        self.tree.set_tooltip_column(0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        content.pack_start(scroll, True, True, 0)
        self.empty = Gtk.Label(label=_("No matching shortcuts"), xalign=0)
        self.empty.set_no_show_all(True)
        content.pack_start(self.empty, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.get_accessible().set_name(_("Shortcut search results"))
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        content.pack_start(self.status, False, False, 0)
        self._keys_changed_handler = window.connect("keys-changed", self.cb_refresh)
        self.connect("destroy", self.cb_destroy)
        self.cb_refresh()
        self.show_all()
        self.search.grab_focus()

    def cb_refresh(self, *args: object) -> None:
        """Re-read menu labels, availability and bindings from their native owners."""
        selection = self.tree.get_selection()
        selected_model, selected_iter = selection.get_selected()
        selected = None
        if selected_iter is not None:
            selected = tuple(
                selected_model.get_value(selected_iter, column) for column in range(3)
            )
        self.store.clear()
        for command in shortcut_commands(self.owner):
            action = resolve_action(self.owner, command.action)
            self.store.append(
                (
                    command.label,
                    command.path,
                    " / ".join(
                        command_accelerators(self.owner.get_application(), command)
                    ),
                    (
                        _("Available")
                        if action and action.get_enabled()
                        else _("Unavailable in this view")
                    ),
                )
            )
        self.cb_search()
        restored = selected is None
        if selected is not None:
            for index in range(len(self.sorted)):
                tree_iter = self.sorted.get_iter(Gtk.TreePath.new_from_indices([index]))
                if all(
                    self.sorted.get_value(tree_iter, column) == value
                    for column, value in enumerate(selected)
                ):
                    selection.select_path(self.sorted.get_path(tree_iter))
                    restored = True
                    break
            if not restored:
                self.search.grab_focus()

    def cb_destroy(self, *args: object) -> None:
        """Disconnect the live binding observer when the reference closes."""
        if self._keys_changed_handler:
            if self.owner.handler_is_connected(self._keys_changed_handler):
                self.owner.disconnect(self._keys_changed_handler)
            self._keys_changed_handler = 0

    def cb_visible(
        self, model: Gtk.TreeModel, treeiter: Gtk.TreeIter, data: object
    ) -> bool:
        """Search displayed labels only, leaving typed action targets private."""
        text = " ".join(
            model.get_value(treeiter, column) for column in range(model.get_n_columns())
        ).casefold()
        return all(word in text for word in self.search.get_text().casefold().split())

    def cb_search(self, *args: object) -> None:
        """Filter the reference without selecting or dispatching an action."""
        self.filtered.refilter()
        matching = len(self.filtered)
        total = len(self.store)
        self.empty.set_visible(matching == 0)
        matching_label = glocale.translation.ngettext(
            "%(count)d matching shortcut",
            "%(count)d matching shortcuts",
            matching,
        ) % {"count": matching}
        total_label = glocale.translation.ngettext(
            "%(count)d registered shortcut",
            "%(count)d registered shortcuts",
            total,
        ) % {"count": total}
        self.status.set_text(
            _("%(matching)s; %(total)s")
            % {"matching": matching_label, "total": total_label}
        )


# -------------------------------------------------------------------------
#
# RecordListHeader
# -------------------------------------------------------------------------
class RecordListHeader(Gtk.Box):
    """Expose a native list's live actions without replacing its model or editor."""

    def __init__(self, title: str, add_hint: str, edit_hint: str) -> None:
        """Resolve actions through the window when the owning view is active."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_no_show_all(True)
        self.get_style_context().add_class("gramps-record-heading")
        self.connect("size-allocate", cb_workspace_pair, 620)
        identity = Gtk.Box(spacing=12)
        identity.set_valign(Gtk.Align.CENTER)
        heading = Gtk.Label(label=title, xalign=0)
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_tooltip_text(title)
        heading.get_style_context().add_class("gramps-workspace-title")
        identity.pack_start(heading, True, True, 0)
        self.count = Gtk.Label(xalign=1)
        self.count.get_style_context().add_class("gramps-record-count")
        identity.pack_end(self.count, False, False, 0)
        self.pack_start(identity, True, True, 0)

        self.actions = Gtk.Box(spacing=8)
        self.add_button = Gtk.Button(label=_("Add"))
        self.add_button.set_action_name("win.Add")
        self.add_button.set_tooltip_text(add_hint)
        self.add_button.get_accessible().set_name(add_hint or _("Add"))
        self.add_button.get_style_context().add_class("suggested-action")
        self.actions.pack_start(self.add_button, False, False, 0)
        # Parent sensitivity combines selection state with the original action's
        # permissions. It never enables a disabled native action.
        self.selection_actions = Gtk.Box(spacing=8)
        self.edit_button = Gtk.Button(label=_("Edit"))
        self.edit_button.set_action_name("win.Edit")
        self.edit_button.set_tooltip_text(edit_hint)
        self.edit_button.get_accessible().set_name(edit_hint or _("Edit"))
        self.selection_actions.pack_start(self.edit_button, False, False, 0)
        self.actions.pack_start(self.selection_actions, False, False, 0)
        self.selected = Gtk.Label(xalign=0)
        self.selected.set_ellipsize(Pango.EllipsizeMode.END)
        self.selected.get_style_context().add_class("dim-label")
        self.actions.pack_start(self.selected, True, True, 0)

        for icon, action, label in (
            ("view-list-symbolic", "win.ListLayouts", _("Saved list layouts")),
            ("document-properties-symbolic", "win.FilterEdit", _("Define filter")),
        ):
            tool = Gtk.Button()
            tool.add(workspace_icon(icon, 18))
            tool.set_action_name(action)
            tool.set_tooltip_text(label)
            tool.get_accessible().set_name(label)
            self.actions.pack_start(tool, False, False, 0)

        menu = Gio.Menu()
        records = Gio.Menu()
        for label, action in (
            (_("Merge selected records…"), "win.Merge"),
            (_("Remove selected records…"), "win.Remove"),
        ):
            records.append(label, action)
        menu.append_section(None, records)
        presentation = Gio.Menu()
        for label, action in (
            (_("Saved list layouts…"), "win.ListLayouts"),
            (_("Configure view…"), "win.ConfigView"),
            (_("Define filter…"), "win.FilterEdit"),
            (_("Sidebar"), "win.Sidebar"),
            (_("Bottom bar"), "win.Bottombar"),
            (_("Export view as spreadsheet…"), "win.ExportTab"),
        ):
            presentation.append(label, action)
        menu.append_section(None, presentation)
        self.more = Gtk.MenuButton()
        self.more.set_image(workspace_icon("view-more-horizontal-symbolic", 18))
        self.more.set_tooltip_text(_("Record and view actions"))
        self.more.get_accessible().set_name(_("Record and view actions"))
        self.more.set_menu_model(menu)
        self.actions.pack_end(self.more, False, False, 0)
        self.pack_start(self.actions, False, False, 0)
        self.callback = config.connect("interface.modern-workspace", self.cb_appearance)
        self.connect("destroy", self.cb_destroy)
        identity.show_all()
        self.actions.show_all()
        self.update(0, 0, 0, False)
        self.cb_appearance()

    def update(self, displayed: int, total: int, selected: int, active: bool) -> None:
        """Display native model counts; retain native selection and permissions."""
        self.count.set_text(
            _("%(shown)d of %(total)d") % {"shown": displayed, "total": total}
        )
        self.count.set_tooltip_text(
            _("Records matching the current filter / all records")
        )
        self.selected.set_text(_("%d selected") % selected if selected else "")
        self.selected.set_tooltip_text(self.selected.get_text())
        self.selection_actions.set_sensitive(selected > 0)
        self.set_sensitive(active)
        if not active:
            self.more.set_active(False)

    def cb_appearance(self, *args: object) -> None:
        """Restore the unchanged Classic list presentation immediately."""
        self.set_visible(config.get("interface.modern-workspace"))

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release the appearance subscription with the list widget."""
        config.disconnect(self.callback)


# -------------------------------------------------------------------------
# SectionNotebook
# -------------------------------------------------------------------------
class SectionNotebook:
    """Present existing notebook pages as a native, reversible section rail."""

    def __init__(self, notebook: Gtk.Notebook) -> None:
        """Keep the original pages, live labels, selection and keyboard handling."""
        self.notebook = notebook
        self.position = notebook.get_tab_pos()
        self.scrollable = notebook.get_scrollable()
        self.jump: Gtk.MenuButton | None = None
        if (
            notebook.get_show_tabs()
            and notebook.get_action_widget(Gtk.PackType.END) is None
        ):
            self.jump = Gtk.MenuButton()
            self.jump.set_no_show_all(True)
            self.jump.set_tooltip_text(_("Jump to section"))
            self.jump.get_accessible().set_name(_("Jump to section"))
            icon = workspace_icon("view-list-symbolic", 18)
            self.jump.add(icon)
            icon.show()
            menu = Gtk.Menu()
            menu.connect("show", self.cb_menu)
            self.jump.set_popup(menu)
            notebook.set_action_widget(self.jump, Gtk.PackType.END)
        self.callback = config.connect(
            "interface.modern-workspace", self.cb_appearance_changed
        )
        notebook.connect("destroy", self.cb_destroy)
        notebook.connect("direction-changed", self.cb_appearance_changed)
        self.cb_appearance_changed()

    def cb_menu(self, menu: Gtk.Menu) -> None:
        """Resolve live labels, including translated plug-in and record counts."""
        for child in menu.get_children():
            child.destroy()
        for index, page in enumerate(self.notebook.get_children()):
            if not page.get_visible():
                continue
            label = self.notebook.get_tab_label(page)
            if not isinstance(label, Gtk.Label):
                label = getattr(page, "label", None)
            title = label.get_text() if isinstance(label, Gtk.Label) else ""
            item = Gtk.CheckMenuItem(label=title or _("Section %d") % (index + 1))
            item.set_draw_as_radio(True)
            item.set_active(index == self.notebook.get_current_page())
            item.set_sensitive(page.is_sensitive())
            item.connect("activate", self.cb_jump, page)
            menu.append(item)
        menu.show_all()

    def cb_jump(self, item: Gtk.MenuItem, page: Gtk.Widget) -> None:
        """Do not select a replacement page if the original has been removed."""
        index = self.notebook.page_num(page)
        if index >= 0 and page.get_visible() and page.is_sensitive():
            self.notebook.set_current_page(index)
            self.notebook.grab_focus()

    def cb_appearance_changed(self, *args: object) -> None:
        """Change only presentation; hidden rule-selector tabs stay hidden."""
        context = self.notebook.get_style_context()
        if self.jump is not None:
            self.jump.set_visible(config.get("interface.modern-workspace"))
        if config.get("interface.modern-workspace"):
            direction = self.notebook.get_direction()
            position = (
                Gtk.PositionType.RIGHT
                if direction == Gtk.TextDirection.RTL
                else Gtk.PositionType.LEFT
            )
            self.notebook.set_tab_pos(position)
            self.notebook.set_scrollable(True)
            context.add_class("gramps-section-notebook")
        else:
            self.notebook.set_tab_pos(self.position)
            self.notebook.set_scrollable(self.scrollable)
            context.remove_class("gramps-section-notebook")

    def cb_destroy(self, notebook: Gtk.Notebook) -> None:
        """Release the configuration observer when its native owner closes."""
        config.disconnect(self.callback)


# -------------------------------------------------------------------------
#
# ActionLabel
#
# -------------------------------------------------------------------------
class ActionLabel:
    """Add a readable caption to an existing icon button without replacing it."""

    def __init__(self, button: Gtk.Button, text: str) -> None:
        """Preserve the original image, callback, tooltip and sensitivity."""
        self.label = Gtk.Label(label=text)
        self.label.set_no_show_all(True)
        image = button.get_child()
        if image is not None:
            button.remove(image)
        content = Gtk.Box(spacing=5)
        if image is not None:
            content.pack_start(image, False, False, 0)
        content.pack_start(self.label, False, False, 0)
        button.add(content)
        button.get_accessible().set_name(button.get_tooltip_text() or text)
        content.show_all()
        self.callbacks = [
            config.connect(key, self.cb_appearance_changed)
            for key in ("interface.modern-workspace", "interface.compact-workspace")
        ]
        button.connect("destroy", self.cb_destroy)
        self.cb_appearance_changed()

    def cb_appearance_changed(self, *args: object) -> None:
        """Keep the compact icon layout available to experienced users."""
        self.label.set_visible(
            config.get("interface.modern-workspace")
            and not config.get("interface.compact-workspace")
        )

    def cb_destroy(self, button: Gtk.Button) -> None:
        """Disconnect observers with the original button's lifetime."""
        for callback in self.callbacks:
            config.disconnect(callback)


# -------------------------------------------------------------------------
# SectionSearch
# -------------------------------------------------------------------------
class SectionSearch(Gtk.Box):
    """Find existing option labels without reading entry values or hiding pages."""

    def __init__(self, notebook: Gtk.Notebook, title: str = "") -> None:
        """Search the current native pages, including dynamically added options."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.notebook = notebook
        self.reveal_tick = 0
        self.reveal_frames = 0
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(_("Find a setting or option…"))
        self.search.connect("changed", self.cb_query_changed)
        self.search.connect("search-changed", self.cb_search)
        self.search.connect("key-press-event", self.cb_search_key)
        self.search.connect("activate", self.cb_activate_search)
        self.search.get_accessible().set_name(_("Find a setting or option"))
        if title:
            bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            bar.connect("size-allocate", cb_workspace_pair, 560)
            bar.get_style_context().add_class("gramps-library-title")
            identity = Gtk.Box(spacing=10)
            identity.pack_start(
                workspace_icon("emblem-system-symbolic", 28), False, False, 0
            )
            identity.pack_start(
                workspace_label(title, "gramps-card-title"), True, True, 0
            )
            bar.pack_start(identity, False, False, 0)
            bar.pack_start(self.search, True, True, 0)
            self.pack_start(bar, False, False, 0)
            bar.show_all()
        else:
            self.pack_start(self.search, False, False, 0)
        self.results = Gtk.ListBox()
        self.results.set_selection_mode(Gtk.SelectionMode.NONE)
        self.result_buttons: list[Gtk.Button] = []
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_min_content_height(100)
        self.scroll.set_max_content_height(220)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.set_no_show_all(True)
        self.scroll.add(self.results)
        self.pack_start(self.scroll, False, False, 0)
        self.guidance = Gtk.Label(xalign=0)
        self.guidance.set_line_wrap(True)
        self.guidance.set_no_show_all(True)
        self.pack_start(self.guidance, False, False, 0)
        self.search.show()
        self.callback = config.connect("interface.modern-workspace", self.cb_appearance)
        self.connect("destroy", self.cb_destroy)
        self.set_no_show_all(True)
        self.cb_appearance()

    def cb_appearance(self, *args: object) -> None:
        """Retain the original preferences layout in classic appearance."""
        self.set_visible(config.get("interface.modern-workspace"))

    def labelled_controls(
        self, widget: Gtk.Widget
    ) -> list[tuple[str, Gtk.Widget, str]]:
        """Read static labels, never editable text, password fields or text buffers."""
        if isinstance(widget, Gtk.Entry):
            return []
        if isinstance(widget, Gtk.Label):
            target = self.label_target(widget)
            return [(widget.get_text(), target, self.control_context(target))]
        result = []
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                result.extend(self.labelled_controls(child))
        return result

    def control_context(self, target: Gtk.Widget) -> str:
        """Return enclosing frame, expander and nested-tab labels for a result."""
        labels = []
        child = target
        parent = child.get_parent()
        while parent is not None and parent is not self.notebook:
            if isinstance(parent, Gtk.Expander):
                label = parent.get_label()
                if label:
                    labels.append(label)
            elif isinstance(parent, Gtk.Frame):
                label = parent.get_label()
                if label:
                    labels.append(label)
            elif isinstance(parent, Gtk.Notebook):
                page_index = parent.page_num(child)
                if page_index >= 0:
                    tab = parent.get_tab_label(child)
                    if isinstance(tab, Gtk.Label) and tab.get_text():
                        labels.append(tab.get_text())
            child = parent
            parent = parent.get_parent()
        return " › ".join(reversed(labels))

    def label_target(self, label: Gtk.Label) -> Gtk.Widget:
        """Resolve explicit, enclosing or adjacent controls without reading values."""
        explicit = label.get_mnemonic_widget()
        if explicit is not None:
            return explicit
        parent = label.get_parent()
        while parent is not None and parent is not self.notebook:
            if isinstance(parent, Gtk.Button):
                return parent
            parent = parent.get_parent()
        grid = label.get_parent()
        if isinstance(grid, Gtk.Grid):
            attachment: Callable[
                [Gtk.Widget, Literal["left-attach", "top-attach", "width"]], int
            ] = grid.child_get_property
            left = attachment(label, "left-attach")
            top = attachment(label, "top-attach")
            width = attachment(label, "width")
            adjacent = grid.get_child_at(left + width, top)
            if adjacent is not None:
                return self.first_control(adjacent) or label
        return label

    def first_control(self, widget: Gtk.Widget) -> Gtk.Widget | None:
        """Find the input in one labelled cell, never an unrelated row or page."""
        if isinstance(
            widget, (Gtk.Entry, Gtk.ComboBox, Gtk.Button, Gtk.Range, Gtk.Switch)
        ):
            return widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                control = self.first_control(child)
                if control is not None:
                    return control
        return None

    def cancel_reveal(self) -> None:
        """Discard a queued destination when the search or its owner changes."""
        if self.reveal_tick:
            self.notebook.remove_tick_callback(self.reveal_tick)
            self.reveal_tick = 0

    def cb_search(self, *args: object) -> None:
        """Offer matching destinations while preserving every page and field."""
        self.guidance.hide()
        self.result_buttons.clear()
        for child in self.results.get_children():
            child.destroy()
        terms = self.search.get_text().casefold().split()
        self.scroll.set_visible(bool(terms))
        if not terms:
            return
        count = 0
        for index in range(self.notebook.get_n_pages()):
            page = self.notebook.get_nth_page(index)
            if page is None:
                continue
            tab = self.notebook.get_tab_label(page)
            title = tab.get_text() if isinstance(tab, Gtk.Label) else ""
            candidates = [(title, page, "")] + self.labelled_controls(page)
            matches = []
            seen_targets = set()
            for caption, target, context in candidates:
                caption = menu_text(caption)
                target_id = id(target)
                if (
                    not caption
                    or target_id in seen_targets
                    or not all(
                        term in (title + " " + context + " " + caption).casefold()
                        for term in terms
                    )
                ):
                    continue
                seen_targets.add(target_id)
                matches.append((caption, target, context))
            caption_counts = {
                caption: sum(item[0] == caption for item in matches)
                for caption, _target, _context in matches
            }
            for match_index, (caption, target, context) in enumerate(matches, 1):
                if caption_counts[caption] > 1:
                    context = context or (_("Option %d") % match_index)
                    caption = context + " › " + caption
                button = Gtk.Button(label=title + " › " + caption)
                button.set_halign(Gtk.Align.FILL)
                button.connect("clicked", self.cb_select, page, target)
                self.results.add(button)
                self.result_buttons.append(button)
                count += 1
        if not count:
            self.results.add(Gtk.Label(label=_("No matching options")))
        self.results.show_all()

    def cb_search_key(self, entry: Gtk.SearchEntry, event: Gdk.EventKey) -> bool:
        """Move keyboard focus from the query to its first matching option."""
        if event.keyval == Gdk.KEY_Down:
            self.cb_search()
            if self.result_buttons:
                self.result_buttons[0].grab_focus()
                return True
        return False

    def cb_activate_search(self, entry: Gtk.SearchEntry) -> None:
        """Open the first current match when Enter is pressed in the query."""
        self.cb_search()
        if self.result_buttons:
            self.result_buttons[0].clicked()

    def cb_query_changed(self, *args: object) -> None:
        """Cancel navigation immediately, before delayed search results refresh."""
        self.cancel_reveal()
        self.guidance.hide()

    def refresh_stale_results(self) -> None:
        """Refresh detached search targets without guessing a replacement."""
        self.cb_search()
        self.guidance.set_text(_("Options changed; choose a refreshed result."))
        self.guidance.show()

    def cb_select(
        self, button: Gtk.Button, page: Gtk.Widget, target: Gtk.Widget
    ) -> None:
        """Navigate without mutating the option or replacing native callbacks."""
        self.cancel_reveal()
        self.guidance.hide()
        index = self.notebook.page_num(page)
        if index < 0 or not (target is page or target.is_ancestor(page)):
            self.refresh_stale_results()
            return
        if index >= 0:
            self.notebook.set_current_page(index)
            child = target
            while child is not self.notebook:
                if isinstance(child, Gtk.Expander):
                    child.set_expanded(True)
                parent = child.get_parent()
                if parent is None:
                    return
                if isinstance(parent, Gtk.Notebook):
                    nested_index = parent.page_num(child)
                    if nested_index >= 0:
                        parent.set_current_page(nested_index)
                child = parent
            self.reveal_frames = 0
            self.reveal_tick = self.notebook.add_tick_callback(
                self.cb_layout_ready, page, target
            )

    def cb_layout_ready(
        self,
        notebook: Gtk.Notebook,
        clock: Gdk.FrameClock,
        page: Gtk.Widget,
        target: Gtk.Widget,
    ) -> bool:
        """Wait one layout frame after expanding sections before reading geometry."""
        self.reveal_frames += 1
        if self.reveal_frames < 2:
            return True
        self.reveal_tick = 0
        return self.cb_reveal(page, target)

    def cb_reveal(self, page: Gtk.Widget, target: Gtk.Widget) -> bool:
        """Focus and reveal a still-current destination after GTK lays it out."""
        if (
            self.notebook.page_num(page) != self.notebook.get_current_page()
            or not (target is page or target.is_ancestor(page))
            or not target.get_mapped()
        ):
            return False
        if target is page:
            if isinstance(page, Gtk.ScrolledWindow):
                for adjustment in (page.get_hadjustment(), page.get_vadjustment()):
                    adjustment.set_value(adjustment.get_lower())
            return False
        if target.is_sensitive():
            target.grab_focus()
        reveal_workspace_target(target, self.notebook)
        return False

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect the appearance observer when the owning dialog closes."""
        self.cancel_reveal()
        config.disconnect(self.callback)


# -------------------------------------------------------------------------
#
# CommandPalette
#
# -------------------------------------------------------------------------
class CommandPalette(Gtk.Dialog):
    """Keyboard-searchable access to the current native menu commands."""

    def __init__(
        self,
        window: Gtk.ApplicationWindow,
        routes: WorkspaceRoutes | None = None,
        views_only: bool = False,
    ) -> None:
        """Build the palette from the current menus and action permissions."""
        super().__init__(
            title=_("Switch view or chart") if views_only else _("Find a command"),
            transient_for=window,
            modal=True,
            destroy_with_parent=True,
        )
        self.owner = window
        self.routes = routes
        self.route_ids = {id(item) for item in routes.commands} if routes else set()
        self.views_only = views_only
        self.set_default_size(560, 480)
        self.get_style_context().add_class("gramps-command-palette")
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.connect("response", self.cb_close)
        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(10)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text(
            _("Search views and chart layouts…")
            if views_only
            else _("Search commands, tools and views…")
        )
        self.search.get_accessible().set_name(
            _("Search views and charts") if views_only else _("Search commands")
        )
        self.search.get_accessible().set_description(
            _(
                "Press Down to browse matches or Enter to run the first available command."
            )
        )
        self.search.connect("search-changed", self.cb_search_changed)
        self.search.connect("activate", self.cb_activate_selected)
        self.search.connect("key-press-event", self.cb_search_key)
        content.pack_start(self.search, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.status.set_max_width_chars(40)
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        content.pack_start(self.status, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.results = Gtk.ListBox()
        self.results.get_accessible().set_name(
            _("Matching views and charts") if views_only else _("Matching commands")
        )
        self.results.connect("key-press-event", self.cb_results_key)
        self.results.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.results.set_activate_on_single_click(True)
        self.results.connect("row-activated", self.cb_activate_row)
        self.commands: dict[Gtk.ListBoxRow, WorkspaceCommand] = {}
        self.shortcuts: dict[Gtk.ListBoxRow, str] = {}
        self.search_text: dict[Gtk.ListBoxRow, str] = {}
        self.query: list[str] = []
        self.headings: list[Gtk.Box] = []
        self.stacked = False
        scroll.connect("size-allocate", self.cb_results_size)
        self.results.set_filter_func(self.cb_filter)
        empty = Gtk.Label(
            label=(
                _("No matching views or charts")
                if views_only
                else _("No matching commands")
            )
        )
        empty.set_line_wrap(True)
        empty.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        empty.set_margin_top(24)
        empty.show()
        self.results.set_placeholder(empty)
        application = window.get_application()
        model = application.get_menubar() if application is not None else None
        choices = menu_commands(model) if model and not views_only else []
        if routes is not None:
            choices.extend(routes.commands)
        for command in choices:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            box.set_border_width(8)
            label = Gtk.Label(label=command.label, xalign=0)
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(32)
            label.get_style_context().add_class("gramps-command-label")
            heading = Gtk.Box(spacing=12)
            if command.action in ("research.select", "research.layout"):
                icon = (
                    "view-family-symbolic"
                    if command.action == "research.layout"
                    else "view-list-symbolic"
                )
                heading.pack_start(workspace_icon(icon, 20), False, False, 0)
            heading.pack_start(label, True, True, 0)
            shortcut = " / ".join(command_accelerators(application, command))
            if shortcut:
                keys = Gtk.Label(label=shortcut, xalign=1)
                keys.set_line_wrap(True)
                keys.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                keys.set_max_width_chars(16)
                keys.get_style_context().add_class("gramps-keycap")
                heading.pack_end(keys, False, False, 0)
                self.headings.append(heading)
            box.pack_start(heading, False, False, 0)
            if command.path:
                path = Gtk.Label(label=command.path, xalign=0)
                path.get_style_context().add_class("dim-label")
                path.set_line_wrap(True)
                path.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                path.set_max_width_chars(40)
                box.pack_start(path, False, False, 0)
            row.add(box)
            display = " › ".join(filter(None, (command.path, command.label)))
            row.set_tooltip_text(display)
            row.get_accessible().set_name(command.label)
            row.get_accessible().set_description(
                "; ".join(filter(None, (command.path, shortcut)))
            )
            action = self.action_for(command)
            row.set_sensitive(bool(action and action.get_enabled()))
            self.commands[row] = command
            self.shortcuts[row] = shortcut
            self.search_text[row] = (display + " " + shortcut).casefold()
            self.results.add(row)
        scroll.add(self.results)
        content.pack_start(scroll, True, True, 0)
        self.show_all()
        self.cb_search_changed(self.search)
        self.search.grab_focus()

    def action_for(self, command: WorkspaceCommand) -> Gio.Action | None:
        """Keep private sidebar actions separate from add-on menu commands."""
        if self.routes is not None and command.action in (
            "research.select",
            "research.layout",
        ):
            if id(command) in self.route_ids:
                return self.routes.actions.lookup_action(command.action.split(".")[1])
            return None
        return resolve_action(self.owner, command.action)

    def cb_results_size(
        self, scroll: Gtk.ScrolledWindow, allocation: Gdk.Rectangle
    ) -> None:
        """Move shortcut labels below commands when text has little room."""
        line = self.search.create_pango_layout("M").get_pixel_size()[1]
        stacked = allocation.width < 28 * max(1, line)
        if stacked == self.stacked:
            return
        self.stacked = stacked
        for heading in self.headings:
            heading.set_orientation(
                Gtk.Orientation.VERTICAL if stacked else Gtk.Orientation.HORIZONTAL
            )
            heading.set_spacing(4 if stacked else 12)

    def cb_filter(self, row: Gtk.ListBoxRow) -> bool:
        """Match cached display text without exposing private action targets."""
        return all(word in self.search_text[row] for word in self.query)

    def cb_search_changed(self, entry: Gtk.SearchEntry) -> None:
        """Refresh action availability before filtering and selecting results."""
        self.query = entry.get_text().casefold().split()
        for row, command in self.commands.items():
            action = self.action_for(command)
            row.set_sensitive(bool(action and action.get_enabled()))
        self.results.invalidate_filter()
        self.results.unselect_all()
        matching = [row for row in self.commands if row.get_child_visible()]
        enabled = [row for row in matching if row.get_sensitive()]
        if enabled:
            self.results.select_row(enabled[0])
        summary = glocale.translation.ngettext(
            "%(count)d matching command", "%(count)d matching commands", len(matching)
        ) % {"count": len(matching)}
        if self.views_only:
            summary = glocale.translation.ngettext(
                "%(count)d destination", "%(count)d destinations", len(matching)
            ) % {"count": len(matching)}
        if matching and not enabled:
            summary = _("No matching command is available in this view.")
        elif len(matching) != len(enabled):
            summary = _("%(matches)s; %(available)d available") % {
                "matches": summary,
                "available": len(enabled),
            }
        self.status.set_text(summary)
        self.status.get_accessible().set_name(summary)

    def cb_results_key(self, results: Gtk.ListBox, event: Gdk.EventKey) -> bool:
        """Return to search from the first enabled result without dispatching."""
        if event.keyval not in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            return False
        first = next(
            (
                row
                for row in self.commands
                if row.get_child_visible() and row.get_sensitive()
            ),
            None,
        )
        if first is not None and results.get_selected_row() == first:
            self.search.grab_focus()
            return True
        return False

    def cb_search_key(self, entry: Gtk.SearchEntry, event: Gdk.EventKey) -> bool:
        """Move from the search field into results with the down arrow."""
        if event.keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            # SearchEntry debounces search-changed, so use the current query.
            self.cb_search_changed(entry)
            selected = self.results.get_selected_row()
            if selected:
                selected.grab_focus()
                return True
        return False

    def cb_activate_selected(self, entry: Gtk.SearchEntry) -> None:
        """Run the selected search result when Enter is pressed."""
        # Gtk.SearchEntry delays search-changed; Enter must use the latest text.
        self.cb_search_changed(entry)
        selected = self.results.get_selected_row()
        if selected:
            self.cb_activate_row(self.results, selected)

    def cb_activate_row(self, results: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        """Recheck action availability, close the palette and use native dispatch."""
        if self.query != self.search.get_text().casefold().split():
            self.cb_search_changed(self.search)
        if row not in self.commands or not row.get_child_visible():
            return
        command = self.commands[row]
        action = self.action_for(command)
        if action and action.get_enabled():
            self.destroy()
            action.activate(command.target)
        else:
            row.set_sensitive(False)
            self.results.unselect_row(row)
            self.cb_search_changed(self.search)

    def cb_close(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close the palette without invoking a command."""
        self.destroy()


# -------------------------------------------------------------------------
#
# WorkspaceHeader
#
# -------------------------------------------------------------------------
class WorkspaceHeader(Gtk.Box):
    """Native view context and command discovery above the original toolbar."""

    def __init__(self, window: Gtk.ApplicationWindow) -> None:
        """Install presentation without taking ownership of plugin widgets."""
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.owner = window
        self.manager: Any = None
        self.context_connections: list[tuple[Any, int]] = []
        self.palette: CommandPalette | None = None
        self.record_search: Any = None
        self.provider: Gtk.CssProvider | None = None
        self.toolbar_holder: Gtk.Box | None = None
        self.classic_host: Gtk.Box | None = None
        self.titlebar: Gtk.HeaderBar | None = None
        self.title_stack: Gtk.Stack | None = None
        self.header_body: Gtk.Box | None = None
        self.fullscreen = False
        self.header_width = 0
        self.header_density = ""
        window.get_style_context().add_class("gramps-workspace")
        self.get_style_context().add_class("gramps-workspace-header")
        self.get_accessible().set_name(_("Workspace controls"))
        self.set_no_show_all(True)
        self.category = Gtk.Label(label=_("Research workspace"), xalign=0)
        self.title = Gtk.Label(label=_("Gramps"), xalign=0)
        self.brand = Gtk.Box(spacing=8)
        self.navigation = Gtk.Button.new_from_icon_name(
            "sidebar-show-symbolic", Gtk.IconSize.BUTTON
        )
        self.navigation.set_action_name("win.Navigator")
        self.navigation.set_tooltip_text(_("Show or hide navigation"))
        self.navigation.get_accessible().set_name(_("Show or hide navigation"))
        self.navigation.set_valign(Gtk.Align.CENTER)
        self.navigation.get_style_context().add_class("flat")
        self.pack_start(self.navigation, False, False, 0)
        self.brand.add(
            Gtk.Image.new_from_icon_name("gramps", Gtk.IconSize.LARGE_TOOLBAR)
        )
        self.brand.add(Gtk.Label(label=_("Gramps"), xalign=0))
        self.brand.get_style_context().add_class("gramps-wordmark")
        self.pack_start(self.brand, False, False, 0)
        self.tree_button = Gtk.Button()
        tree_content = Gtk.Box(spacing=10)
        self.tree_name = Gtk.Label(label=_("Family trees"), xalign=0)
        self.review_icon = Gtk.Image.new_from_icon_name(
            "changes-prevent-symbolic", Gtk.IconSize.MENU
        )
        self.review_icon.set_no_show_all(True)
        self.review_icon.set_tooltip_text(_("Read-only tree"))
        tree_content.pack_start(self.review_icon, False, False, 0)
        self.tree_name.set_max_width_chars(32)
        self.tree_name.set_ellipsize(Pango.EllipsizeMode.END)
        tree_content.pack_start(self.tree_name, True, True, 0)
        tree_content.pack_end(
            Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.MENU),
            False,
            False,
            0,
        )
        self.tree_button.add(tree_content)
        self.tree_button.set_action_name("win.Open")
        self.tree_button.set_valign(Gtk.Align.CENTER)
        self.tree_button.get_style_context().add_class("gramps-tree-selector")
        self.pack_start(self.tree_button, False, False, 0)
        self.storage_state = Gtk.Label(xalign=0)
        self.storage_state.get_style_context().add_class("gramps-storage-state")
        self.storage_state.set_ellipsize(Pango.EllipsizeMode.END)
        self.storage_state.set_max_width_chars(20)
        self.pack_start(self.storage_state, False, False, 0)
        self.view_context = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.title.get_style_context().add_class("gramps-workspace-view")
        for label in (self.category, self.title):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(24)
            self.view_context.pack_start(label, False, False, 0)
        self.view_switcher = Gtk.Button()
        self.view_switcher.set_valign(Gtk.Align.CENTER)
        self.view_switcher.get_style_context().add_class("gramps-view-switcher")
        switch_content = Gtk.Box(spacing=8)
        switch_content.pack_start(self.view_context, True, True, 0)
        switch_content.pack_end(
            workspace_icon("pan-down-symbolic", 18), False, False, 0
        )
        self.view_switcher.add(switch_content)
        self.view_switcher.get_accessible().set_name(_("Switch view or chart"))
        self.view_switcher.set_action_name("win.WorkspaceViews")
        self.pack_start(self.view_switcher, False, False, 0)
        inspector = Gtk.Button.new_from_icon_name(
            "sidebar-show-symbolic", Gtk.IconSize.BUTTON
        )
        inspector.set_tooltip_text(_("Show or hide the research inspector"))
        inspector.get_accessible().set_name(_("Show or hide the research inspector"))
        self.inspector_button = inspector
        inspector.connect("clicked", self.cb_toggle_inspector)
        inspector.set_valign(Gtk.Align.CENTER)
        self.pack_end(inspector, False, False, 0)
        self.create = Gtk.MenuButton()
        self.create.set_valign(Gtk.Align.CENTER)
        create_content = Gtk.Box(spacing=6)
        create_content.add(
            Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.MENU)
        )
        self.create_label = Gtk.Label(label=_("New"))
        create_content.add(self.create_label)
        self.create.add(create_content)
        self.create.get_accessible().set_name(_("Create a record"))
        self.create.set_tooltip_text(_("Create a record"))
        self.create.get_style_context().add_class("suggested-action")
        choices = Gio.Menu()
        for group, entries in (
            (
                _("Family"),
                (
                    (_("Person"), "Person"),
                    (_("Family"), "Family"),
                    (_("Event"), "Event"),
                    (_("Place"), "Place"),
                ),
            ),
            (
                _("Evidence"),
                (
                    (_("Source"), "Source"),
                    (_("Citation"), "Citation"),
                    (_("Repository"), "Repository"),
                    (_("Media"), "Media"),
                    (_("Note"), "Note"),
                ),
            ),
            (_("DNA"), ((_("DNA test"), "DNATest"), (_("DNA match"), "DNAMatch"))),
        ):
            section = Gio.Menu()
            for title, kind in entries:
                section.append(title, "win." + kind + "Add")
            choices.append_section(group, section)
        self.create.set_menu_model(choices)
        self.pack_end(self.create, False, False, 0)
        self.tools = Gtk.MenuButton()
        tool_content = Gtk.Box(spacing=6)
        tool_content.add(
            Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.MENU)
        )
        self.tools_label = Gtk.Label(label=_("View tools"))
        tool_content.add(self.tools_label)
        self.tools.add(tool_content)
        tool_content.show_all()
        self.tools.get_accessible().set_name(_("View tools"))
        self.tools.set_tooltip_text(_("All native toolbar commands and view choices"))
        self.tools.set_no_show_all(True)
        self.tool_popover = Gtk.Popover.new(self.tools)
        self.tool_scroll = Gtk.ScrolledWindow()
        self.tool_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.tool_scroll.set_min_content_width(240)
        self.tool_viewport = Gtk.Viewport()
        self.tool_scroll.add(self.tool_viewport)
        tool_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tool_box.pack_start(self.tool_scroll, False, False, 0)
        panels = Gtk.Button(label=_("Show research panels"))
        panels.connect("clicked", self.cb_show_research_panels)
        tool_box.pack_start(panels, False, False, 0)
        tool_box.show_all()
        self.tool_popover.add(tool_box)
        self.tools.set_popover(self.tool_popover)
        self.pack_end(self.tools, False, False, 0)
        search = Gtk.Button()
        search_content = Gtk.Box(spacing=10)
        search_content.pack_start(
            Gtk.Image.new_from_icon_name("system-search-symbolic", Gtk.IconSize.MENU),
            False,
            False,
            0,
        )
        self.search_label = Gtk.Label(
            label=_("Search people, records, commands…"), xalign=0
        )
        self.search_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.search_label.set_max_width_chars(32)
        search_content.pack_start(self.search_label, True, True, 0)
        self.search_shortcut = Gtk.Label()
        self.search_shortcut.set_no_show_all(True)
        self.search_shortcut.get_style_context().add_class("gramps-keycap")
        search_content.pack_end(self.search_shortcut, False, False, 0)
        self.search_button = search
        search.get_accessible().set_name(_("Find a record or command"))
        search.add(search_content)
        search.get_style_context().add_class("gramps-global-search")
        search.set_halign(Gtk.Align.END)
        search.set_valign(Gtk.Align.CENTER)
        search.connect("clicked", self.cb_open_search)
        self.pack_end(search, False, False, 0)
        action = Gio.SimpleAction.new("WorkspaceCommands", None)
        action.connect("activate", self.cb_open_palette)
        window.add_action(action)
        search_action = Gio.SimpleAction.new("WorkspaceSearch", None)
        search_action.connect("activate", self.cb_open_search)
        window.add_action(search_action)
        views_action = Gio.SimpleAction.new("WorkspaceViews", None)
        views_action.connect("activate", self.cb_open_views)
        window.add_action(views_action)
        app = window.get_application()
        if (
            app is not None
            and not app.get_actions_for_accel("<Primary><Shift>k")
            and not app.get_accels_for_action("win.WorkspaceViews")
        ):
            app.set_accels_for_action("win.WorkspaceViews", ["<Primary><Shift>k"])
        if app is not None and not app.get_actions_for_accel("<Primary>k"):
            app.set_accels_for_action("win.WorkspaceSearch", ["<Primary>k"])
        for name, key, reverse in (
            ("WorkspaceNextRegion", "<Primary>F6", False),
            ("WorkspacePreviousRegion", "<Primary><Shift>F6", True),
        ):
            region_action = Gio.SimpleAction.new(name, None)
            region_action.connect("activate", self.cb_move_focus, reverse)
            window.add_action(region_action)
            detailed = "win." + name
            if (
                app is not None
                and not app.get_actions_for_accel(key)
                and not app.get_accels_for_action(detailed)
            ):
                app.set_accels_for_action(detailed, [key])
        window.connect("keys-changed", self.cb_shortcuts_changed)
        self.cb_shortcuts_changed()
        self.callbacks = [
            config.connect(key, self.cb_appearance_changed)
            for key in (
                "interface.modern-workspace",
                "interface.compact-workspace",
                "interface.workspace-palette",
                "interface.workspace-text-scale",
                "interface.workspace-reduce-motion",
                "interface.workspace-large-controls",
                "interface.toolbar-on",
            )
        ]
        self.settings = window.get_settings()
        self.theme_handler = self.settings.connect(
            "notify::gtk-theme-name", self.cb_appearance_changed
        )
        self.font_handler = self.settings.connect(
            "notify::gtk-font-name", self.cb_appearance_changed
        )
        self.motion_handler = self.settings.connect(
            "notify::gtk-enable-animations", self.cb_appearance_changed
        )
        window.connect("destroy", self.cb_destroy)
        for child in self.get_children():
            child.show_all()
        self.connect("size-allocate", self.cb_header_size)
        self.cb_appearance_changed()

    def cb_header_size(self, widget: Gtk.Widget, allocation: Gdk.Rectangle) -> None:
        """Measure the header itself, excluding native window controls."""
        self.header_width = allocation.width
        self.reflow_header()

    def cb_move_focus(
        self, action: Gio.SimpleAction, parameter: GLib.Variant | None, reverse: bool
    ) -> None:
        """Cycle through live regions without selecting a record or changing views."""
        if self.manager is None or Gtk.grab_get_current() is not None:
            return
        notebook = self.manager.notebook
        page = notebook.get_nth_page(notebook.get_current_page())
        candidates = (
            self if self.get_visible() else self.toolbar_holder,
            self.manager.ebox,
            getattr(self.manager, "workspace_tasks", None),
            page,
            getattr(self.manager, "workspace_inspector", None),
        )
        regions = [
            region
            for region in candidates
            if region is not None
            and region.get_mapped()
            and region.is_sensitive()
            and region.get_toplevel() is self.owner
        ]
        direction = Gtk.DirectionType.TAB_FORWARD
        if reverse:
            regions.reverse()
            direction = Gtk.DirectionType.TAB_BACKWARD
        focus = self.owner.get_focus()
        if focus is not None:
            for index, region in enumerate(regions):
                if focus is region or focus.is_ancestor(region):
                    regions = regions[index + 1 :] + regions[:index]
                    break
        for region in regions:
            if region.child_focus(direction):
                return

    def reflow_header(self) -> None:
        """Keep primary actions reachable at narrow widths and large text sizes."""
        if not self.header_width:
            return
        scale = config.get("interface.workspace-text-scale")
        width = self.header_width * 100 / max(100, min(200, scale))
        density = "narrow" if width < 680 else "medium" if width < 1060 else "wide"
        drawer = min(640, max(120, self.header_width - 48))
        if self.tool_scroll.get_min_content_width() != drawer:
            self.tool_scroll.set_min_content_width(drawer)
        if density == self.header_density:
            return
        self.header_density = density
        wide = density == "wide"
        narrow = density == "narrow"
        self.set_spacing(4 if narrow else 10)
        self.brand.set_visible(not narrow)
        self.create_label.set_visible(not narrow)
        self.storage_state.set_visible(wide)
        self.view_context.set_visible(wide)
        self.view_switcher.set_visible(wide)
        self.tools_label.set_visible(not narrow)
        self.search_label.set_visible(not narrow)
        self.tree_name.set_max_width_chars(14 if narrow else 26)
        self.search_shortcut.set_visible(wide and bool(self.search_shortcut.get_text()))
        style = self.get_style_context()
        if narrow:
            style.add_class("gramps-narrow")
        else:
            style.remove_class("gramps-narrow")

    def bind_titlebar(self, body: Gtk.Box) -> None:
        """Install native window controls before realisation, preserving Quartz chrome."""
        if is_quartz() or not config.get("interface.modern-workspace"):
            body.pack_start(self, False, False, 0)
            return
        self.header_body = Gtk.Box()
        body.pack_start(self.header_body, False, False, 0)
        self.header_body.show()
        self.titlebar = Gtk.HeaderBar()
        self.titlebar.set_decoration_layout(":minimize,maximize,close")
        self.titlebar.set_show_close_button(True)
        self.titlebar.get_style_context().add_class("gramps-window-chrome")
        self.title_stack = Gtk.Stack()
        self.title_stack.set_homogeneous(False)
        self.title_stack.set_hexpand(True)
        title = Gtk.Label()
        title.set_ellipsize(Pango.EllipsizeMode.END)
        self.owner.bind_property(
            "title", title, "label", GObject.BindingFlags.SYNC_CREATE
        )
        self.title_stack.add_named(title, "classic")
        self.title_stack.add_named(self, "workspace")
        self.titlebar.set_custom_title(self.title_stack)
        title.show()
        self.title_stack.show()
        self.titlebar.show()
        self.owner.set_titlebar(self.titlebar)
        self.context_connections.append(
            (self.owner, self.owner.connect("window-state-event", self.cb_window_state))
        )
        self.update_titlebar()

    def cb_window_state(self, window: Gtk.Window, event: Gdk.EventWindowState) -> bool:
        """Keep workspace commands reachable when fullscreen hides window chrome."""
        fullscreen = bool(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        if fullscreen != self.fullscreen:
            self.fullscreen = fullscreen
            self.update_titlebar()
        return False

    def update_titlebar(self) -> None:
        """Switch content without recreating the owner of native managed windows."""
        if self.title_stack is None or self.header_body is None:
            return
        parent = self.get_parent()
        target = self.header_body if self.fullscreen else self.title_stack
        if parent is not target:
            if isinstance(parent, Gtk.Container):
                parent.remove(self)
            if target is self.title_stack:
                self.title_stack.add_named(self, "workspace")
            else:
                self.header_body.pack_start(self, True, True, 0)
        modern = config.get("interface.modern-workspace")
        self.title_stack.set_visible_child_name(
            "workspace" if modern and not self.fullscreen else "classic"
        )
        self.set_visible(modern)
        if self.titlebar is not None:
            self.titlebar.set_decoration_layout(":minimize,maximize,close")
            self.titlebar.set_show_close_button(True)

    def bind_toolbar(self, holder: Gtk.Box, classic_host: Gtk.Box) -> None:
        """Keep the live native toolbar in a compact, keyboard-accessible drawer."""
        self.toolbar_holder = holder
        self.classic_host = classic_host
        self.cb_appearance_changed()

    def bind_manager(self, manager: Any) -> None:
        """Attach live tree context after native histories and DisplayState exist."""
        self.manager = manager
        for signal in ("database-changed", "no-database"):
            callback = manager.dbstate.connect(signal, self.cb_tree_changed)
            self.context_connections.append((manager.dbstate, callback))
        self.cb_tree_changed()
        self.cb_appearance_changed()

    def cb_tree_changed(self, *args: object) -> None:
        """Show tree identity without assuming a backend is local or writable."""
        if self.palette is not None:
            self.palette.destroy()
        database = self.manager.dbstate.db
        text = database.get_dbname() if database.is_open() else _("Open a family tree")
        if database.is_open() and database.readonly:
            text += " · " + _("Read-only")
        self.tree_name.set_text(text)
        self.review_icon.set_visible(bool(database.is_open() and database.readonly))
        self.tree_button.get_accessible().set_name(_("Manage family trees: %s") % text)
        self.tree_button.set_tooltip_text(_("Manage family trees: %s") % text)
        if not database.is_open():
            state = _("No tree open")
        elif database.readonly:
            state = _("Read-only tree")
        elif database.get_feature("storage-kind") == "file":
            state = _("Local tree")
        else:
            state = _("Tree open")
        self.storage_state.set_text(state)
        self.create.set_sensitive(bool(database.is_open() and not database.readonly))

    def set_view(self, category: str, title: str) -> None:
        """Display the current registered category and view name."""
        self.category.set_text(category)
        self.category.set_visible(category != title)
        self.title.set_text(title)
        self.title.set_tooltip_text(title)
        self.view_switcher.get_accessible().set_name(
            _("Switch view or chart · %s") % title
        )
        self.cb_shortcuts_changed()

    def cb_shortcuts_changed(self, *args: object) -> None:
        """Show only the actions' actual native accelerator labels."""
        keys = command_accelerators(
            self.owner.get_application(),
            WorkspaceCommand("", "", "win.WorkspaceViews", None),
        )
        self.view_switcher.set_tooltip_text(
            _("Switch view or chart (%s)") % " / ".join(keys)
            if keys
            else _("Switch view or chart")
        )
        labels = command_accelerators(
            self.owner.get_application(),
            WorkspaceCommand("", "", "win.WorkspaceSearch", None),
        )
        label = " / ".join(labels)
        self.search_shortcut.set_text(label)
        self.search_shortcut.set_visible(
            self.header_density in ("", "wide") and bool(label)
        )
        self.search_button.set_tooltip_text(
            _("Find a record or command (%s)") % label
            if label
            else _("Find a record or command")
        )

    def cb_open_palette(self, *args: object) -> None:
        """Open one palette, rebuilding commands from the live menus each time."""
        self.open_palette(False)

    def cb_open_views(self, *args: object) -> None:
        """Show the view directory even when the sidebar is hidden."""
        self.open_palette(True)

    def open_palette(self, views_only: bool) -> None:
        """Reuse the registered sidebar's typed actions, not copied destinations."""
        if self.palette is not None:
            self.palette.present()
            return
        navigator = getattr(self.manager, "navigator", None)
        sidebar = getattr(navigator, "research_sidebar", None)
        routes = getattr(sidebar, "workspace_routes", None)
        if not isinstance(routes, WorkspaceRoutes) or not routes.commands:
            routes = None
            views_only = False
        self.palette = CommandPalette(self.owner, routes, views_only)
        self.palette.connect("destroy", self.cb_palette_destroyed)

    def cb_show_research_panels(self, button: Gtk.Button) -> None:
        """Restore hidden research panels from a permanently reachable control."""
        self.tool_popover.popdown()
        self.manager.workspace_inspector.show_dock()

    def cb_toggle_inspector(self, button: Gtk.Button) -> None:
        """Toggle the shared inspector without replacing add-on panels."""
        if self.manager is not None and self.manager.workspace_inspector.compact:
            self.manager.workspace_inspector.open_popover(button)
            return
        config.set(
            "interface.workspace-inspector",
            not config.get("interface.workspace-inspector"),
        )

    def cb_open_search(self, *args: object) -> None:
        """Open tree-local search after the native manager has been bound."""
        if self.manager is None:
            self.cb_open_palette()
            return
        if self.record_search is not None:
            self.record_search.present()
            return
        from gramps.gui.recordworkspace import RecordSearch

        self.record_search = RecordSearch(self.manager)
        self.record_search.connect("destroy", self.cb_search_destroyed)

    def cb_search_destroyed(self, dialog: Gtk.Dialog) -> None:
        """Release a closed tree-local search."""
        self.record_search = None

    def cb_palette_destroyed(self, dialog: Gtk.Dialog) -> None:
        """Release a closed palette so the next one uses current actions."""
        self.palette = None

    def cb_appearance_changed(self, *args: object) -> None:
        """Apply live appearance preferences without changing system settings."""
        screen = self.owner.get_screen()
        if self.provider:
            Gtk.StyleContext.remove_provider_for_screen(screen, self.provider)
            self.provider = None
        modern = config.get("interface.modern-workspace")
        self.set_visible(modern)
        self.update_titlebar()
        if hasattr(self, "menu_bar"):
            self.owner.set_show_menubar(not modern)
            self.menu_bar.set_visible(modern)
        self.tools.set_visible(modern and config.get("interface.toolbar-on"))
        if self.toolbar_holder is not None and self.classic_host is not None:
            parent = self.toolbar_holder.get_parent()
            destination = self.tool_viewport if modern else self.classic_host
            if parent is not destination:
                if isinstance(parent, Gtk.Container):
                    parent.remove(self.toolbar_holder)
                if modern:
                    destination.add(self.toolbar_holder)
                    self.tool_scroll.show_all()
                else:
                    self.classic_host.pack_start(self.toolbar_holder, False, False, 0)
                    self.classic_host.reorder_child(self.toolbar_holder, 1)
                self.toolbar_holder.show()
            if self.manager is not None and hasattr(self.manager, "navigator"):
                navigator = self.manager.navigator
                selector = navigator.select_button
                target = self.toolbar_holder if modern else navigator.top
                parent = selector.get_parent()
                if parent is not target:
                    if isinstance(parent, Gtk.Container):
                        parent.remove(selector)
                    target.pack_end(selector, False, False, 0)
                selector.set_visible(len(navigator.stack.get_children()) > 1)
        if not modern:
            return
        self.reflow_header()
        try:
            css = (Path(DATA_DIR) / "workspace.css").read_bytes()
            theme = (self.settings.get_property("gtk-theme-name") or "").lower()
            if "highcontrast" not in theme and "high-contrast" not in theme:
                css += b"\n" + palette_css(config.get("interface.workspace-palette"))
                if config.get("interface.workspace-palette") and not config.get(
                    "utf8.selected-font"
                ):
                    css += b'\n.gramps-workspace, .gramps-managed-window, .gramps-command-palette { font-family: "Segoe UI", "Noto Sans", sans-serif; }'
            if config.get(
                "interface.workspace-reduce-motion"
            ) or not self.settings.get_property("gtk-enable-animations"):
                css += (
                    b"\n.gramps-workspace *, .gramps-managed-window *, "
                    b".gramps-command-palette * { transition: none; }"
                )
            if config.get("interface.workspace-large-controls"):
                css += b"\n" + large_control_css()
            elif config.get("interface.compact-workspace"):
                css += b"\n.gramps-workspace-header { padding: 8px 14px; } "
                css += b".gramps-navigation button { padding: 3px 8px; } "
                css += b"treeview.view { -GtkTreeView-vertical-separator: 2; }"
            css += b"\n" + text_scale_css(
                config.get("interface.workspace-text-scale"),
                self.settings.get_property("gtk-font-name"),
            )
            provider = Gtk.CssProvider()
            provider.load_from_data(css)
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            self.provider = provider
        except (OSError, GLib.Error):
            LOG.warning("Unable to load the native workspace stylesheet", exc_info=True)

    def cb_destroy(self, window: Gtk.Window) -> None:
        """Disconnect configuration observers and release the style provider."""
        for owner, callback in self.context_connections:
            owner.disconnect(callback)
        for callback in self.callbacks:
            config.disconnect(callback)
        self.settings.disconnect(self.theme_handler)
        self.settings.disconnect(self.font_handler)
        self.settings.disconnect(self.motion_handler)
        if self.provider:
            Gtk.StyleContext.remove_provider_for_screen(
                window.get_screen(), self.provider
            )
            self.provider = None


# -------------------------------------------------------------------------
# WorkspaceTask
# -------------------------------------------------------------------------
@dataclass
class WorkspaceTask:
    """A tree-local reference to a registered view and active record."""

    view_id: str
    title: str
    nav_type: str | None
    handle: str | None
    nav_group: int = 0
    pinned: bool = False
    panel: Gtk.Widget | None = None
    state: dict[str, Any] = field(default_factory=dict)
    icon: str = "document-properties-symbolic"
    draft_token: object = field(default_factory=object)
    addon_drafts: list[TaskDraft] = field(default_factory=list)
    inspector_state: dict[str, Any] = field(default_factory=dict)

    def clear_drafts(self) -> None:
        """Erase this task's values without unregistering shared live components."""
        for draft in self.addon_drafts:
            draft.payload.clear()
        self.addon_drafts.clear()


# -------------------------------------------------------------------------
# WorkspaceTasks
# -------------------------------------------------------------------------
class WorkspaceTasks(Gtk.Box):
    """Native view and pinned-record tabs sharing the existing view lifecycle."""

    def __init__(self, manager: Any) -> None:
        """Keep task references isolated to the current database lifetime."""
        super().__init__(spacing=4)
        self.manager = manager
        self.tasks: list[WorkspaceTask] = []
        self.task_controls: list[tuple[WorkspaceTask, Gtk.ToggleButton, Gtk.Button]] = (
            []
        )
        self.current: WorkspaceTask | None = None
        self.restoring = False
        self.refresh_source = 0
        self.restore_source = 0
        self.tree_closing = False
        self.tree_token = object()
        self.get_style_context().add_class("gramps-task-strip")
        self.set_name("research-tasks")
        self.set_no_show_all(True)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.tabs = Gtk.Box(spacing=4)
        self.scroller.add(self.tabs)
        self.pack_start(self.scroller, True, True, 0)
        self.pin = Gtk.Button.new_from_icon_name(
            "list-add-symbolic", Gtk.IconSize.BUTTON
        )
        self.pin.set_tooltip_text(_("Keep this record in a separate task tab"))
        self.pin.connect("clicked", self.cb_pin)
        self.pack_end(self.pin, False, False, 0)
        self.connections: list[tuple[Any, int]] = []
        self.bound_histories: set[tuple[str, int]] = set()
        for signal, callback in (
            ("database-changed", self.cb_database_changed),
            ("no-database", self.cb_tree_changed),
        ):
            ident = manager.dbstate.connect(signal, callback)
            self.connections.append((manager.dbstate, ident))
        for kind in (
            "Person",
            "Family",
            "Event",
            "Place",
            "Source",
            "Citation",
            "Repository",
            "Media",
            "Note",
            "DNATest",
            "DNAMatch",
        ):
            history = manager.uistate.get_history(kind, 0)
            ident = history.connect("active-changed", self.cb_active_changed)
            self.connections.append((history, ident))
            self.bound_histories.add((kind, 0))
        self.appearance_callback = config.connect(
            "interface.modern-workspace", self.cb_appearance_changed
        )
        self.connect("destroy", self.cb_destroy)
        self.cb_appearance_changed()

    def cb_appearance_changed(self, *args: object) -> None:
        """Keep the original shell available without removing task references."""
        self.set_visible(config.get("interface.modern-workspace"))
        if not config.get("interface.modern-workspace"):
            for task in list(self.tasks):
                if task.panel is not None:
                    task.panel.destroy()

    def cb_tree_changed(self, *args: object) -> None:
        """Never carry a record handle or tab from one database into another."""
        self.tree_closing = True
        self.tree_token = object()
        self.cancel_restore()
        if self.refresh_source:
            GLib.source_remove(self.refresh_source)
            self.refresh_source = 0
        for task in list(self.tasks):
            task.clear_drafts()
            if task.panel is not None:
                task.panel.destroy()
        self.tasks.clear()
        self.current = None
        self.render()

    def cb_database_changed(self, *args: object) -> None:
        """Resume only after native histories have settled on the new tree."""
        self.cb_tree_changed()
        self.tree_closing = False
        self.refresh_source = GLib.idle_add(self.cb_refresh)

    def cb_refresh(self) -> bool:
        """Populate the initial task after the tree-open signal sequence."""
        self.refresh_source = 0
        self.update_view()
        return False

    def cb_active_changed(self, *args: object) -> None:
        """Follow native selection unless a task is being restored."""
        if not self.restoring:
            self.cancel_restore()
            self.capture_current()
            self.update_view()

    def capture_current(self) -> None:
        """Save outgoing controls before the shared view changes record or page."""
        page = self.manager.active_page
        task = self.current
        if (
            task is None
            or task.panel is not None
            or self.restoring
            or self.tree_closing
            or page is None
            or page.pdata.id != task.view_id
        ):
            return
        capture = getattr(page, "capture_task_state", None)
        context = self.draft_context(task)
        database = self.manager.dbstate.db
        if callable(capture) and not self.restore_source:
            task.state = capture()
        inspector = getattr(self.manager, "workspace_inspector", None)
        capture_inspector = getattr(inspector, "capture_task_state", None)
        if callable(capture_inspector) and not self.restore_source:
            task.inspector_state = capture_inspector(task.nav_type, task.handle)
        registry = getattr(page, "task_drafts", None)
        if isinstance(registry, TaskDraftRegistry):
            task.addon_drafts = registry.capture(
                context,
                database,
                lambda: self.draft_is_current(task, page, database, context),
            )

    def draft_context(self, task: WorkspaceTask) -> TaskDraftContext:
        """Describe navigation without giving callbacks mutable task objects."""
        return TaskDraftContext(
            task.draft_token,
            self.tree_token,
            task.view_id,
            task.nav_type,
            task.nav_group,
            task.handle,
        )

    def draft_is_current(
        self,
        task: WorkspaceTask,
        page: Any,
        database: Any,
        context: TaskDraftContext,
    ) -> bool:
        """Reject reentrant navigation and even reuse of the same database object."""
        return (
            self.current is task
            and any(item is task for item in self.tasks)
            and self.manager.active_page is page
            and self.manager.dbstate.db is database
            and not self.tree_closing
            and self.draft_context(task) == context
        )

    def cancel_restore(self) -> None:
        """Discard deferred geometry work when its task or tree is no longer active."""
        if self.restore_source:
            GLib.source_remove(self.restore_source)
            self.restore_source = 0

    def cb_restore_position(
        self, task: WorkspaceTask, page: Any, database: Any, handle: str | None
    ) -> bool:
        """Apply geometry only to the same live task, view and database."""
        self.restore_source = 0
        if (
            self.current is task
            and task.handle == handle
            and self.manager.active_page is page
            and self.manager.dbstate.db is database
            and not self.tree_closing
        ):
            self.restoring = True
            try:
                page.restore_task_position(task.state)
            finally:
                self.restoring = False
        return False

    def update_view(self) -> None:
        """Represent the active native view using its stable plugin identity."""
        page = self.manager.active_page
        if page is None or self.restoring or self.tree_closing:
            return
        kind = page.navigation_type()
        group = getattr(page, "nav_group", 0)
        if kind and (kind, group) not in self.bound_histories:
            history = self.manager.uistate.get_history(kind, group)
            ident = history.connect("active-changed", self.cb_active_changed)
            self.connections.append((history, ident))
            self.bound_histories.add((kind, group))
        handle = self.manager.uistate.get_active(kind, group) if kind else None
        title = page.pdata.name
        if handle and self.manager.dbstate.is_open():
            try:
                label, record = navigation_label(self.manager.dbstate.db, kind, handle)
            except HandleError:
                label, record = None, None
            if record is None:
                handle = None
            if label:
                title = _("%(view)s · %(record)s") % {
                    "view": page.pdata.name,
                    "record": label,
                }
                if page.pdata.id == "personworkspaceview" and isinstance(
                    record, Person
                ):
                    title = name_displayer.display(record)
                elif page.pdata.id == "familyworkspaceview":
                    title = _("Family tree")
        task = next(
            (
                item
                for item in self.tasks
                if not item.pinned and item.view_id == page.pdata.id
            ),
            None,
        )
        if (
            self.current is not None
            and self.current.view_id == page.pdata.id
            and self.current.handle == handle
            and self.current.pinned
        ):
            task = self.current
        if task is None:
            task = WorkspaceTask(page.pdata.id, title, kind, handle, group)
            self.tasks.append(task)
        task.title, task.nav_type, task.handle, task.nav_group = (
            title,
            kind,
            handle,
            group,
        )
        icon = getattr(page.pdata, "stock_icon", None)
        if isinstance(icon, str) and icon:
            task.icon = icon
        self.current = task
        self.render()

    def render(self) -> None:
        """Render task names as text, retaining keyboard access and close actions."""
        tree_token = self.tree_token
        focused_task = None
        focused_control = None
        if not self.tree_closing and self.get_visible():
            window = self.get_toplevel()
            focus = window.get_focus() if hasattr(window, "get_focus") else None
            while focus is not None:
                for task, button, close in self.task_controls:
                    if focus is button:
                        focused_task, focused_control = task, "tab"
                        break
                    if focus is close:
                        focused_task, focused_control = task, "close"
                        break
                if focused_task is not None:
                    break
                focus = focus.get_parent()
        has_panel = bool(self.current and self.current.panel is not None)
        destination = (
            getattr(self.current.panel, "navigation_destination", None)
            if self.current
            else None
        )
        navigator = getattr(self.manager, "navigator", None)
        changed = getattr(navigator, "panel_changed", None)
        if callable(changed):
            changed(destination)
        if hasattr(self.manager, "workspace_split"):
            self.manager.workspace_split.set_visible(not has_panel)
        inspector = getattr(self.manager, "workspace_inspector", None)
        if inspector is not None:
            if has_panel:
                inspector.dock.hide()
            else:
                inspector.cb_visibility()
        for item in self.tasks:
            if item.panel is not None:
                item.panel.set_visible(item is self.current)
        for child in self.tabs.get_children():
            child.destroy()
        self.task_controls = []
        for task in self.tasks:
            row = Gtk.Box(spacing=0)
            row.get_style_context().add_class("gramps-task-tab")
            if task is self.current:
                row.get_style_context().add_class("gramps-task-active")
            button = Gtk.ToggleButton()
            label = Gtk.Label(label=task.title)
            label.set_width_chars(17)
            label.set_max_width_chars(21)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            content = Gtk.Box(spacing=8)
            content.pack_start(
                Gtk.Image.new_from_icon_name(task.icon, Gtk.IconSize.MENU),
                False,
                False,
                0,
            )
            content.pack_start(label, True, True, 0)
            button.add(content)
            button.set_active(task is self.current)
            button.set_tooltip_text(task.title)
            button.connect("clicked", self.cb_open, task)
            row.pack_start(button, True, True, 0)
            close = Gtk.Button.new_from_icon_name(
                "window-close-symbolic", Gtk.IconSize.MENU
            )
            close.set_tooltip_text(_("Close task: %s") % task.title)
            close.connect("clicked", self.cb_close_task, task)
            row.pack_end(close, False, False, 0)
            self.tabs.pack_start(row, False, False, 0)
            self.task_controls.append((task, button, close))
            if task is self.current:
                row.connect("size-allocate", self.cb_reveal_task)
        self.pin.set_sensitive(
            bool(self.current and self.current.handle and self.current.panel is None)
        )
        self.scroller.show_all()
        self.pin.show()
        if (
            focused_task is not None
            and tree_token is self.tree_token
            and not self.tree_closing
            and self.get_visible()
        ):
            destination = next(
                (item for item in self.task_controls if item[0] is focused_task), None
            )
            if destination is None and self.current is not None:
                destination = next(
                    (item for item in self.task_controls if item[0] is self.current),
                    None,
                )
                focused_control = "tab"
            if destination is not None:
                (
                    destination[1] if focused_control == "tab" else destination[2]
                ).grab_focus()
            elif (
                not any(item is focused_task for item in self.tasks)
                and self.current is None
            ):
                page = getattr(self.manager, "active_page", None)
                if isinstance(page, Gtk.Widget) and page.get_visible():
                    page.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def cb_reveal_task(self, row: Gtk.Widget, allocation: Gdk.Rectangle) -> None:
        """Keep the active task readable when the strip scrolls horizontally."""
        adjustment = self.scroller.get_hadjustment()
        start = allocation.x
        end = start + allocation.width
        if start < adjustment.get_value():
            adjustment.set_value(start)
        elif end > adjustment.get_value() + adjustment.get_page_size():
            adjustment.set_value(end - adjustment.get_page_size())

    def cb_pin(self, button: Gtk.Button) -> None:
        """Freeze the current record reference before continuing in a fresh tab."""
        if (
            self.current is not None
            and self.current.handle
            and self.current.panel is None
        ):
            previous = self.current
            self.capture_current()
            if self.current is not previous or self.tree_closing:
                return
            self.current.pinned = True
            self.current = None
            self.update_view()
            if self.current is not None:
                self.current.state = dict(previous.state)
                self.current.addon_drafts = [
                    draft.clone(self.current.draft_token)
                    for draft in previous.addon_drafts
                    if draft.registration.active
                    and draft.registration.task_token is None
                ]

    def cb_open(self, button: Gtk.ToggleButton | None, task: WorkspaceTask) -> None:
        """Resolve live view indices and restore the record in its native history."""
        if not any(item is task for item in self.tasks) or self.tree_closing:
            return
        tree_token = self.tree_token
        self.capture_current()
        self.cancel_restore()
        if (
            tree_token is not self.tree_token
            or self.tree_closing
            or not any(item is task for item in self.tasks)
        ):
            return
        if task.panel is not None:
            self.current = task
            self.render()
            return
        self.restoring = True
        try:
            for category, views in enumerate(self.manager.get_views()):
                for index, (pdata, _viewclass) in enumerate(views):
                    if pdata.id == task.view_id:
                        self.manager.goto_page(category, index)
                        if tree_token is not self.tree_token or self.tree_closing:
                            return
                        if (
                            task.nav_type
                            and task.handle
                            and self.manager.dbstate.is_open()
                        ):
                            try:
                                record = self.manager.dbstate.db.method(
                                    "get_%s_from_handle", task.nav_type
                                )(task.handle)
                            except HandleError:
                                record = None
                            if record is None:
                                task.handle = None
                                task.title = _("Record no longer available")
                            self.manager.uistate.set_active(
                                task.handle, task.nav_type, task.nav_group
                            )
                        if tree_token is not self.tree_token or self.tree_closing:
                            return
                        self.current = task
                        page = self.manager.active_page
                        if task.state and hasattr(page, "restore_task_state"):
                            page.restore_task_state(task.state)
                            if tree_token is not self.tree_token or self.tree_closing:
                                return
                            self.restore_source = GLib.timeout_add(
                                50,
                                self.cb_restore_position,
                                task,
                                page,
                                self.manager.dbstate.db,
                                task.handle,
                            )
                        context = self.draft_context(task)
                        database = self.manager.dbstate.db
                        inspector = getattr(self.manager, "workspace_inspector", None)
                        restore_inspector = getattr(
                            inspector, "restore_task_state", None
                        )
                        if callable(restore_inspector) and task.inspector_state:
                            restore_inspector(
                                task.inspector_state, task.nav_type, task.handle
                            )
                            if tree_token is not self.tree_token or self.tree_closing:
                                return
                        registry = getattr(page, "task_drafts", None)
                        if isinstance(registry, TaskDraftRegistry):
                            registry.restore(
                                task.addon_drafts,
                                context,
                                database,
                                lambda: self.draft_is_current(
                                    task, page, database, context
                                ),
                            )
                        return
        finally:
            self.restoring = False
            self.render()

    def cb_close_task(self, button: Gtk.Button, task: WorkspaceTask) -> None:
        """Close the task reference without destroying native views or editors."""
        if task.panel is not None:
            task.panel.destroy()
            return
        self.tasks.remove(task)
        task.clear_drafts()
        if self.current is task:
            self.cancel_restore()
            self.current = None
            if self.tasks:
                self.cb_open(None, self.tasks[-1])
                return
        self.render()

    def open_panel(self, title: str, panel: Gtk.Widget) -> None:
        """Keep a tree-local review beside native views without replacing plugins."""
        self.capture_current()
        self.cancel_restore()
        task = WorkspaceTask("review", title, None, None, panel=panel)
        self.tasks.append(task)
        self.current = task
        panel.set_no_show_all(True)
        self.manager.workspace_host.pack_start(panel, True, True, 0)
        panel.connect("destroy", self.cb_panel_destroyed, task)
        if isinstance(panel, Gtk.Container):
            for child in panel.get_children():
                child.show_all()
        self.render()

    def cb_panel_destroyed(self, panel: Gtk.Widget, task: WorkspaceTask) -> None:
        """Drop closed review decisions and restore the previous native task."""
        if task not in self.tasks:
            return
        self.tasks.remove(task)
        if self.current is task:
            self.current = None
            if self.tasks and not self.tree_closing:
                self.cb_open(None, self.tasks[-1])
                return
        self.render()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect observers when the native main window closes."""
        for task in self.tasks:
            task.clear_drafts()
        if self.refresh_source:
            GLib.source_remove(self.refresh_source)
        self.cancel_restore()
        for owner, ident in self.connections:
            owner.disconnect(ident)
        config.disconnect(self.appearance_callback)
