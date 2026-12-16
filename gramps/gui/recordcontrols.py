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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Shared controls for local review and explicitly authorised service actions."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable
from threading import BoundedSemaphore
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gui.workspace import reveal_workspace_target

_WORKERS = BoundedSemaphore(3)


def _label(value: str, heading: bool = False) -> Gtk.Label:
    """Wrap plain text without interpreting provider-supplied markup."""
    label = Gtk.Label(label=value, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(50)
    if heading:
        label.get_style_context().add_class("gramps-person-section")
    return label


def cb_action_added(flow: Gtk.FlowBox, widget: Gtk.Widget) -> None:
    """Keep non-selectable layout wrappers out of the keyboard focus order."""
    row = widget if isinstance(widget, Gtk.FlowBoxChild) else widget.get_parent()
    if isinstance(row, Gtk.FlowBoxChild) and row.get_parent() is flow:
        row.set_can_focus(False)


def _actions() -> Gtk.FlowBox:
    """Allow action rows and comparison columns to stack when space is tight."""
    flow = Gtk.FlowBox()
    flow.set_selection_mode(Gtk.SelectionMode.NONE)
    flow.connect_after("add", cb_action_added)
    flow.set_min_children_per_line(1)
    flow.set_max_children_per_line(3)
    flow.set_row_spacing(6)
    flow.set_column_spacing(10)
    return flow


def wrap_review_action(button: Gtk.Button) -> None:
    """Keep a full text label and usable target at narrow widths and high zoom."""
    button.set_size_request(-1, 44)
    caption = button.get_child()
    if isinstance(caption, Gtk.Label):
        caption.set_line_wrap(True)
        caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        caption.set_justify(Gtk.Justification.CENTER)
        caption.show()


def _button(title: str, callback: Callable[..., None], *args: Any) -> Gtk.Button:
    """Provide a full-size keyboard action."""
    button = Gtk.Button(label=title)
    wrap_review_action(button)
    button.connect("clicked", callback, *args)
    return button


def _check(title: str) -> Gtk.CheckButton:
    """Keep review choices keyboard accessible and legible at high zoom."""
    button = Gtk.CheckButton(label=title)
    button.get_accessible().set_name(title)
    wrap_review_action(button)
    return button


def _link(url: str, title: str) -> Gtk.LinkButton:
    """Share action sizing without changing native link behaviour."""
    link = Gtk.LinkButton.new_with_label(url, title)
    wrap_review_action(link)
    return link


def _combo(title: str) -> Gtk.ComboBoxText:
    """Avoid widening the page to fit the longest provider or result title."""
    combo = Gtk.ComboBoxText()
    combo.get_accessible().set_name(title)
    combo.set_size_request(-1, 44)
    for renderer in combo.get_cells():
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        renderer.set_property("max-width-chars", 36)
    return combo


def _focus_result(target: Gtk.Widget) -> None:
    """Move focus now and reveal the new control after its first layout."""
    target.grab_focus()
    first_frame = True

    def cb_reveal(widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        """Never scroll after a later focus change or a detached result."""
        nonlocal first_frame
        window = widget.get_toplevel()
        focus = window.get_focus() if isinstance(window, Gtk.Window) else None
        if (
            not widget.get_mapped()
            or focus is None
            or not (focus is widget or focus.is_ancestor(widget))
        ):
            return False
        if first_frame:
            first_frame = False
            return True
        reveal_workspace_target(widget, margin=12)
        return False

    target.add_tick_callback(cb_reveal)


def _clear(container: Gtk.Container) -> None:
    """Retire callbacks and all data shown for the previous selection."""
    for child in container.get_children():
        child.destroy()
