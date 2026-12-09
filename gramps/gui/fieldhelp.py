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
"""Local explanations of native controls without reading or changing their values."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
from collections.abc import Callable

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# ControlHelp
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ControlHelp:
    """Explicit developer-supplied labels and explanations, with no stored values."""

    title: str
    description: str
    scope: str
    setting: str = ""


# -------------------------------------------------------------------------
# ControlShortcut
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class ControlShortcut:
    """Explicit native key metadata without an executable command or record value."""

    accelerator: str
    description: str
    available: bool = True


def install_window_help(owner: Gtk.Window) -> None:
    """Offer focused-control Help after ordinary native key handling."""
    if not getattr(owner, "_gramps_control_help_signal", None):
        owner._gramps_control_help_signal = owner.connect_after(
            "key-press-event", cb_control_help_key
        )


def set_native_help_button(owner: Gtk.Window, button: Gtk.Button) -> None:
    """Declare the existing Help button without replacing its native callback."""
    owner._gramps_native_help_button = button


def set_control_shortcuts(
    widget: Gtk.Widget, provider: Callable[[], tuple[ControlShortcut, ...]]
) -> None:
    """Declare a read-only provider for this control's original key handlers."""
    widget._gramps_control_shortcuts = provider
    if not getattr(widget, "_gramps_control_shortcuts_signal", None):
        widget._gramps_control_shortcuts_signal = widget.connect(
            "destroy", cb_release_shortcuts
        )


def cb_release_shortcuts(widget: Gtk.Widget) -> None:
    """Release a captured native tab provider when its GTK control is destroyed."""
    widget._gramps_control_shortcuts = None


def control_shortcuts(widget: Gtk.Widget | None) -> tuple[ControlShortcut, ...]:
    """Read declared local commands from the focus's enclosing native controls."""
    result: dict[tuple[str, str], ControlShortcut] = {}
    candidate = widget
    while candidate is not None and not isinstance(candidate, Gtk.Window):
        provider = getattr(candidate, "_gramps_control_shortcuts", None)
        if callable(provider):
            for shortcut in provider():
                if isinstance(shortcut, ControlShortcut):
                    result.setdefault(
                        (shortcut.accelerator, shortcut.description), shortcut
                    )
        candidate = candidate.get_parent()
    return tuple(result.values())


def native_help_button(owner: Gtk.Window) -> Gtk.Button | None:
    """Resolve only an explicit same-window button or native Help response."""
    button = getattr(owner, "_gramps_native_help_button", None)
    if button is None and isinstance(owner, Gtk.Dialog):
        button = owner.get_widget_for_response(Gtk.ResponseType.HELP)
    if (
        isinstance(button, Gtk.Button)
        and button.get_toplevel() is owner
        and button.get_visible()
        and button.is_sensitive()
    ):
        return button
    return None


def set_control_help(
    widget: Gtk.Widget,
    title: str,
    description: str,
    scope: str,
    setting: str = "",
) -> None:
    """Opt a native field into Shift+F1 using only explicit descriptive metadata."""
    widget._gramps_control_help = ControlHelp(title, description, scope, setting)
    if not getattr(widget, "_gramps_control_help_signal", None):
        widget._gramps_control_help_signal = widget.connect(
            "key-press-event", cb_control_help_key
        )


def cb_control_help_key(widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
    """Explain a field without consuming its ordinary editing or Help shortcuts."""
    modifiers = event.state & (
        Gdk.ModifierType.SHIFT_MASK
        | Gdk.ModifierType.CONTROL_MASK
        | Gdk.ModifierType.MOD1_MASK
        | Gdk.ModifierType.SUPER_MASK
    )
    if event.keyval != Gdk.KEY_F1 or modifiers != Gdk.ModifierType.SHIFT_MASK:
        return False
    owner = widget.get_toplevel()
    if isinstance(owner, Gtk.Window):
        show_control_help(owner, None if widget is owner else widget)
        return True
    return False


def set_date_control_help(widget: Gtk.Widget) -> None:
    """Explain native date semantics without inspecting the date being edited."""
    set_control_help(
        widget,
        _("Recorded date"),
        _(
            "Enter a date using the current language's native date notation, or "
            "open Date selection for structured controls. An unknown day or "
            "month can remain unspecified; a year-only date does not imply a "
            "known day.\n\n"
            "Regular, Before, After, About, From, To, Range and Span retain their "
            "distinct meanings. Range records uncertainty between two dates; "
            "Span records a period extending from one date to another. "
            "Estimated and Calculated describe the date's quality separately "
            "from its precision and modifier.\n\n"
            "The calendar selector retains the native Gregorian, Julian, Hebrew, "
            "French Republican, Persian, Islamic and Swedish calendars. "
            "Dual dating and the applicable new-year convention remain available "
            "in Date selection.\n\n"
            "Text only preserves recorded wording that cannot be represented as "
            "a structured date. It may be flagged by the native date indicator "
            "and cannot supply the same chronological calculations as a parsed "
            "date. Opening this explanation does not parse, convert or alter "
            "the field. The owning editor's normal save rules still apply."
        ),
        _("Current date field in its native editor"),
    )


def set_privacy_control_help(widget: Gtk.Widget) -> None:
    """Explain the existing privacy flag without reading or toggling it."""
    set_control_help(
        widget,
        _("Record or reference privacy"),
        _(
            "The closed lock marks this record or reference as private; the "
            "open lock clears that flag. The native owner editor controls when "
            "the change is saved.\n\n"
            "Private data remains in the local family tree. Reports and exports "
            "have their own privacy and living-person options; review those "
            "options before producing or sharing output. A public flag does "
            "not publish a record or send it to a provider.\n\n"
            "A reference's privacy applies to that attachment. Shared records "
            "and other attachments retain their own flags. This control does "
            "not grant access permissions, encrypt the database or change "
            "sharing consent. Opening this explanation leaves all flags unchanged."
        ),
        _("Current record or reference in its native editor"),
    )


def control_description(widget: Gtk.Widget | None) -> ControlHelp:
    """Read explicit metadata, avoiding tooltips that may contain record values."""
    candidate = widget
    while candidate is not None and not isinstance(candidate, Gtk.Window):
        info = getattr(candidate, "_gramps_control_help", None)
        if isinstance(info, ControlHelp):
            return info
        candidate = candidate.get_parent()
    return ControlHelp(
        _("Focused control"),
        _(
            "This control has no additional field explanation. Use its existing "
            "native Help for the complete workflow reference."
        ),
        _("Current native window"),
    )


def explanation_label(text: str) -> Gtk.Label:
    """Keep descriptions selectable and readable without interpreting markup."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_max_width_chars(64)
    label.set_selectable(True)
    return label


def show_control_help(owner: Gtk.Window, widget: Gtk.Widget | None = None) -> None:
    """Display the focused control's local explanation and explicit native Help route."""
    if not owner.get_visible():
        return
    previous = getattr(owner, "_gramps_control_help_dialog", None)
    if previous is not None:
        previous.present()
        return
    target = widget if widget is not None else owner.get_focus()
    if target is not None and target.get_toplevel() is not owner:
        return
    info = control_description(target)
    shortcuts = control_shortcuts(target)
    dialog = Gtk.Dialog(
        title=_("Explain focused control"),
        transient_for=owner,
        modal=True,
        destroy_with_parent=True,
    )
    owner._gramps_control_help_dialog = dialog
    owner_alive = [True]

    def cb_owner_destroyed(window: Gtk.Window) -> None:
        """Retire this captured owner before nested dialog execution returns."""
        owner_alive[0] = False
        dialog.destroy()

    owner_connection = owner.connect("destroy", cb_owner_destroyed)
    dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
    dialog.set_default_response(Gtk.ResponseType.CLOSE)
    dialog.set_default_size(500, 260)
    content = dialog.get_content_area()
    content.set_border_width(12)
    content.set_spacing(10)
    title = explanation_label(info.title)
    title.get_style_context().add_class("workspace-title")
    content.pack_start(title, False, False, 0)
    content.pack_start(explanation_label(_("Scope: %s") % info.scope), False, False, 0)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(100)
    reading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    reading.pack_start(explanation_label(info.description), False, False, 0)
    if shortcuts:
        heading = explanation_label(_("Keyboard commands in this control"))
        heading.get_style_context().add_class("workspace-title")
        reading.pack_start(heading, False, False, 0)
        for shortcut in shortcuts:
            key, modifiers = Gtk.accelerator_parse(shortcut.accelerator)
            keys = Gtk.accelerator_get_label(key, modifiers)
            label = _("%(keys)s — %(command)s") % {
                "keys": keys,
                "command": shortcut.description,
            }
            if not shortcut.available:
                label = _("%s (currently unavailable)") % label
            reading.pack_start(explanation_label(label), False, False, 0)
        reading.pack_start(
            explanation_label(
                _(
                    "These are this control's existing commands. Selection, edit "
                    "state and read-only rules still apply. This explanation does "
                    "not execute a command or change any key binding."
                )
            ),
            False,
            False,
            0,
        )
    scroll.add(reading)
    content.pack_start(scroll, True, True, 0)
    if info.setting:
        technical = Gtk.Expander(label=_("Setting reference"))
        technical.add(explanation_label(info.setting))
        content.pack_start(technical, False, False, 0)
    help_button = native_help_button(owner)
    help_action = (
        owner.lookup_action("UserManual")
        if isinstance(owner, Gtk.ApplicationWindow)
        else None
    )
    if help_button is not None or (
        help_action is not None and help_action.get_enabled()
    ):
        dialog.add_button(_("Open native Help"), Gtk.ResponseType.HELP)
    dialog.show_all()
    try:
        response = dialog.run()
    finally:
        dialog.destroy()
        if getattr(owner, "_gramps_control_help_dialog", None) is dialog:
            owner._gramps_control_help_dialog = None
        if owner_alive[0]:
            owner.disconnect(owner_connection)
    if not owner_alive[0] or not owner.get_visible():
        return
    if (
        target is not None
        and target.get_realized()
        and target.get_toplevel() is owner
        and target.is_sensitive()
    ):
        target.grab_focus()
    if response == Gtk.ResponseType.HELP:
        current_help_button = native_help_button(owner)
        if (
            help_button is not None
            and current_help_button is not None
            and current_help_button is help_button
        ):
            current_help_button.clicked()
        elif (
            help_action is not None
            and help_action.get_enabled()
            and owner.lookup_action("UserManual") is help_action
        ):
            help_action.activate(None)
