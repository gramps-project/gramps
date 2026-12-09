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
"""Named native column layouts with explicit schema compatibility checks."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


def layout_error(
    layout: Any, view: str, columns: list[tuple[str, int, str | None]], tree: bool
) -> str:
    """Reject stale indices and malformed settings before changing the live view."""
    if not isinstance(layout, dict) or layout.get("version") != 1:
        return _("This saved layout has an unsupported format.")
    if (
        layout.get("view") != view
        or layout.get("columns") != [list(column) for column in columns]
        or layout.get("tree") is not tree
    ):
        return _(
            "This layout uses different view columns or language. The saved layout is retained."
        )
    rank, visible, widths = (layout.get(key) for key in ("rank", "visible", "widths"))
    if (
        not isinstance(rank, list)
        or not isinstance(visible, list)
        or not isinstance(widths, list)
    ):
        return _("The saved column layout is invalid.")
    if (
        len(rank) != len(columns)
        or any(type(value) is not int for value in rank + visible + widths)
        or sorted(rank) != list(range(len(columns)))
        or not visible
        or len(set(visible)) != len(visible)
        or not set(visible).issubset(rank)
        or len(widths) != len(rank)
        or any(value < 16 or value > 10000 for value in widths)
        or type(layout.get("sort")) is not int
        or layout["sort"] not in visible
        or type(layout.get("direction")) is not int
        or layout["direction"] not in (0, 1)
    ):
        return _("The saved column layout is invalid.")
    if tree and (rank[0] != 0 or 0 not in visible):
        return _("The first hierarchy column must remain visible and first.")
    return ""


def layout_summary(
    layout: dict[str, Any], columns: list[tuple[str, int, str | None]]
) -> str:
    """Describe a validated preset through its saved model-column identities."""
    rank = layout["rank"]
    visible_ids = set(layout["visible"])
    visible = [columns[identity][0] for identity in rank if identity in visible_ids]
    hidden = [columns[identity][0] for identity in rank if identity not in visible_ids]
    direction = _("ascending") if layout["direction"] == 0 else _("descending")
    return _(
        "Visible columns, left to right: %(visible)s\n"
        "Hidden columns: %(hidden)s\nSort: %(sort)s — %(direction)s"
    ) % {
        "visible": ", ".join(visible),
        "hidden": ", ".join(hidden) or _("None"),
        "sort": columns[layout["sort"]][0],
        "direction": direction,
    }


# -------------------------------------------------------------------------
# ListLayouts
# -------------------------------------------------------------------------
class ListLayouts(Gtk.Dialog):
    """Manage presets in the owning view's original configuration manager."""

    def __init__(self, view: Any) -> None:
        """Capture the owning tree and retain every other view setting."""
        super().__init__(
            title=_("Saved list layouts"), transient_for=view.uistate.window
        )
        self.view = view
        self.database = view.dbstate.db
        self.pending_saves: dict[str, dict[str, Any]] = getattr(
            view._config, "_gramps_pending_layout_saves", {}
        )
        if not isinstance(self.pending_saves, dict):
            self.pending_saves = {}
        view._config._gramps_pending_layout_saves = self.pending_saves
        self.set_modal(True)
        self.set_default_size(520, 320)
        self.get_style_context().add_class("gramps-managed-window")
        self.add_button(_("Close"), Gtk.ResponseType.CLOSE)
        self.connect("response", self.cb_close)
        box = self.get_content_area()
        box.set_border_width(16)
        box.set_spacing(12)
        explanation = Gtk.Label(
            label=_(
                "Save column order, visible columns, widths and sorting for this view. Your current filters and selection are retained."
            ),
            xalign=0,
        )
        explanation.set_line_wrap(True)
        explanation.set_max_width_chars(55)
        box.pack_start(explanation, False, False, 0)
        self.choices = Gtk.ComboBoxText()
        self.choices.get_accessible().set_name(_("Saved list layouts"))
        self.choices.connect("changed", self.cb_selected)
        box.pack_start(self.choices, False, False, 0)
        self.summary = Gtk.Label(xalign=0)
        self.summary.set_line_wrap(True)
        self.summary.set_max_width_chars(55)
        self.summary.set_no_show_all(True)
        self.summary.get_accessible().set_name(_("Selected layout details"))
        box.pack_start(self.summary, False, False, 0)
        actions = Gtk.Box(spacing=8)
        self.apply_button = Gtk.Button(label=_("Apply layout"))
        self.apply_button.get_style_context().add_class("suggested-action")
        self.apply_button.connect("clicked", self.cb_apply)
        actions.pack_start(self.apply_button, False, False, 0)
        self.remove_button = Gtk.Button(label=_("Remove saved layout"))
        self.remove_button.connect("clicked", self.cb_remove)
        actions.pack_start(self.remove_button, False, False, 0)
        box.pack_start(actions, False, False, 0)
        self.name = Gtk.Entry()
        self.name.set_max_length(120)
        self.name.set_placeholder_text(_("Name for the current layout"))
        self.name.get_accessible().set_name(_("Name for the current layout"))
        box.pack_start(self.name, False, False, 0)
        self.save_button = Gtk.Button(label=_("Save current layout"))
        self.save_button.connect("clicked", self.cb_save)
        box.pack_start(self.save_button, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(55)
        box.pack_start(self.status, False, False, 0)
        self.refresh(next(iter(self.pending_saves), None))
        self.show_all()

    def saved(self) -> dict[str, Any] | None:
        """Validate the container without erasing unknown persisted content."""
        data = self.view._config.get("layouts.saved")
        if isinstance(data, dict) and all(isinstance(name, str) for name in data):
            return deepcopy(data)
        return None

    def available(self) -> bool:
        """Reject an inactive view, changed tree or ongoing native operation."""
        return (
            self.view.active
            and self.view.dbstate.db is self.database
            and self.database.is_open()
            and self.view.uistate.viewmanager.hpane.get_sensitive()
        )

    def refresh(self, name: str | None = None) -> None:
        """Keep incompatible presets visible for deliberate removal or reuse."""
        self.choices.remove_all()
        data = self.saved()
        for item in sorted(data or {}, key=str.casefold):
            self.choices.append(item, item)
        if name is not None:
            self.choices.set_active_id(name)
        elif data:
            self.choices.set_active(0)
        self.cb_selected(self.choices)
        if data is None:
            self.status.set_text(
                _(
                    "Saved layouts could not be read. Existing settings have been retained."
                )
            )

    def cb_selected(self, choices: Gtk.ComboBoxText) -> None:
        """Explain compatibility before offering to apply the selected preset."""
        name = choices.get_active_id()
        data = self.saved()
        selected = data is not None and name is not None
        layout = data.get(name) if data is not None and name is not None else None
        error = self.view.layout_error(layout) if selected else ""
        pending_name = next(
            (
                item
                for item in self.pending_saves
                if name is not None and item.casefold() == name.casefold()
            ),
            None,
        )
        if pending_name is not None:
            self.name.set_text(pending_name)
            self.save_button.set_label(_("Retry saving layout"))
            self.status.set_text(
                _(
                    "This layout has not been saved to disk. Retry saves its original captured columns and sorting."
                )
            )
        else:
            self.save_button.set_label(_("Save current layout"))
            self.status.set_text(error)
        if layout is not None and not error:
            self.summary.set_text(layout_summary(layout, self.view.COLUMNS))
            self.summary.show()
        else:
            self.summary.set_text("")
            self.summary.hide()
        self.apply_button.set_sensitive(layout is not None and not error)
        self.remove_button.set_sensitive(name is not None and data is not None)

    def cb_save(self, button: Gtk.Button) -> None:
        """Save only a newly named preset; never silently replace another."""
        if not self.available():
            self.status.set_text(
                _("Return to the original list before changing its layouts.")
            )
            return
        name = self.name.get_text().strip()
        data = self.saved()
        if data is None:
            self.refresh()
            return
        if not name:
            self.status.set_text(_("Enter a layout name."))
            return
        pending_name = next(
            (item for item in self.pending_saves if name.casefold() == item.casefold()),
            None,
        )
        if pending_name is not None:
            captured = deepcopy(self.pending_saves[pending_name])
            data[pending_name] = captured
            self.view._config.set("layouts.saved", data)
            if not self.view._config.save_with_result():
                self.refresh(pending_name)
                self.status.set_text(
                    _(
                        "The layout could not be saved to disk. Its original columns and sorting remain available; choose Retry saving layout to try again."
                    )
                )
                return
            self.pending_saves.clear()
            self.refresh(pending_name)
            self.status.set_text(_("Layout saved."))
            return
        if any(existing.casefold() == name.casefold() for existing in data):
            self.status.set_text(
                _("A layout with this name already exists. Choose another name.")
            )
            return
        layout = self.view.capture_layout()
        error = self.view.layout_error(layout)
        if error:
            self.status.set_text(error)
            return
        data[name] = layout
        self.view._config.set("layouts.saved", data)
        if not self.view._config.save_with_result():
            self.pending_saves[name] = deepcopy(layout)
            self.refresh(name)
            self.status.set_text(
                _(
                    "The layout could not be saved to disk. Its original columns and sorting remain available; choose Retry saving layout to try again."
                )
            )
            return
        self.pending_saves.clear()
        self.refresh(name)
        self.status.set_text(_("Layout saved."))

    def cb_apply(self, button: Gtk.Button) -> None:
        """Apply through the native view after rechecking tree and schema."""
        name = self.choices.get_active_id()
        data = self.saved()
        if self.available() and data is not None and name in data:
            self.status.set_text(
                self.view.apply_layout(data[name]) or _("Layout applied.")
            )
        else:
            self.status.set_text(
                _("Return to the original list before changing its layouts.")
            )

    def cb_remove(self, button: Gtk.Button) -> None:
        """Remove only the explicitly selected saved preset."""
        name = self.choices.get_active_id()
        data = self.saved()
        if not self.available():
            if name is not None:
                self.status.set_text(
                    _("Return to the original list before changing its layouts.")
                )
            return
        if data is None:
            self.refresh()
            return
        if name is None or name not in data:
            return

        previous = deepcopy(data)
        previous_pending = deepcopy(self.pending_saves)
        del data[name]
        self.view._config.set("layouts.saved", data)
        if not self.view._config.save_with_result():
            self.view._config.set("layouts.saved", previous)
            self.pending_saves.clear()
            self.pending_saves.update(previous_pending)
            self.refresh(name)
            self.status.set_text(
                _(
                    "The layout removal could not be saved to disk. The layout remains available; choose Remove saved layout to retry."
                )
            )
            return

        self.pending_saves.clear()
        self.refresh()
        self.status.set_text(_("Layout removed."))

    def cb_close(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close the transient without applying another layout."""
        self.destroy()
