#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps project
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

"""Selective defaults for explicitly supported native preference controls."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import logging
from typing import Any, TYPE_CHECKING

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk, Pango

if TYPE_CHECKING:
    from gramps.gen.utils.configmanager import ConfigManager
    from gramps.gui.configure import ConfigureDialog

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)

# An opt-in list prevents paths, credentials, account/provider settings and
# tree-owned format definitions from entering a generic application reset.
SUPPORTED_KEYS = frozenset(
    (
        "preferences.place-auto",
        "preferences.coord-format",
        "preferences.patronimic-surname",
        "preferences.date-format",
        "preferences.age-display-precision",
        "preferences.age-rounded-year",
        "preferences.age-after-death",
        "preferences.calendar-format-report",
        "preferences.calendar-format-input",
        "preferences.february-29",
        "interface.statusbar",
        "behavior.surname-guessing",
        "preferences.family-relation-type",
        "interface.hide-lds",
        "preferences.no-surname-text",
        "preferences.no-given-text",
        "preferences.no-record-text",
        "preferences.private-surname-text",
        "preferences.private-given-text",
        "preferences.private-record-text",
        "behavior.date-about-range",
        "behavior.date-after-range",
        "behavior.date-before-range",
        "behavior.max-age-prob-alive",
        "behavior.max-gen-estimate",
        "behavior.max-sib-age-diff",
        "behavior.min-generation-years",
        "behavior.avg-generation-gap",
        "behavior.generation-depth",
        "behavior.use-tips",
        "behavior.autoload",
        "preferences.use-last-view",
        "behavior.spellcheck",
        "interface.sidebar-text",
        "interface.toolbar-clipboard",
        "interface.toolbar-reports",
        "interface.toolbar-tools",
        "interface.toolbar-addons",
        "interface.toolbar-preference",
        "interface.toolbar-style",
        "interface.grampletbar-close",
        "preferences.invalid-date-format",
        "interface.surname-box-height",
        "interface.note-preview-length",
        "preferences.tag-on-import",
        "preferences.tag-on-import-format",
        "preferences.default-source",
        "preferences.family-warn",
        "interface.dont-ask",
        "behavior.owner-warn",
        "behavior.immediate-warn",
        "behavior.pop-plugin-status",
        "interface.modern-workspace",
        "interface.compact-workspace",
        "interface.workspace-palette",
        "interface.workspace-text-scale",
        "interface.workspace-inspector",
    )
)


# -------------------------------------------------------------------------
#
# ResetControl
#
# -------------------------------------------------------------------------
@dataclass(eq=False)
class ResetControl:
    """Keep an exact native control and its value adapter together."""

    widget: Gtk.Widget
    key: str
    label: str
    read: Callable[[], Any]
    write: Callable[[Any], None]
    accepts: Callable[[Any], bool]
    describe: Callable[[Any], str]
    token: Callable[[], Any]
    page: Gtk.Widget | None = None


# -------------------------------------------------------------------------
#
# ResetCapture
#
# -------------------------------------------------------------------------
@dataclass
class ResetCapture:
    """Detach the exact values reviewed before native callbacks can run."""

    control: ResetControl
    current: Any
    default: Any
    native: Any
    token: Any


# -------------------------------------------------------------------------
#
# PreferenceResetDesk
#
# -------------------------------------------------------------------------
class PreferenceResetDesk:
    """Review selected defaults without bypassing native control callbacks."""

    def __init__(self, owner: "ConfigureDialog", manager: "ConfigManager") -> None:
        """Bind the desk to one live application preferences window."""
        self.owner = owner
        self.manager = manager
        self.controls: list[ResetControl] = []
        self.page_start = 0
        self.dialog: Gtk.Dialog | None = None
        self.closed = False
        self.busy = False
        self.button = Gtk.Button(label=_("Review category defaults…"))
        self.button.set_tooltip_text(
            _("Review and select supported settings in the current category.")
        )
        self.button.connect("clicked", self.cb_open)
        owner.panel.connect("switch-page", self.cb_switch_page)
        owner.window.connect("destroy", self.cb_retire)

    def begin_page(self) -> None:
        """Start capturing controls constructed by one native page builder."""
        self.page_start = len(self.controls)

    def finish_page(self, page: Gtk.Widget) -> None:
        """Assign the actual constructed notebook page to its controls."""
        for control in self.controls[self.page_start :]:
            control.page = page

    def register(
        self,
        widget: Gtk.Widget,
        key: str,
        label: str,
        read: Callable[[], Any],
        write: Callable[[Any], None],
        accepts: Callable[[Any], bool],
        describe: Callable[[Any], str] = str,
        token: Callable[[], Any] = lambda: None,
    ) -> None:
        """Opt an exact supported control into the reset review."""
        if key in SUPPORTED_KEYS and self.manager.has_default(key):
            self.controls.append(
                ResetControl(widget, key, label, read, write, accepts, describe, token)
            )

    def register_choice(
        self,
        widget: Gtk.ComboBox,
        key: str,
        label: str,
        values: tuple[Any, ...],
        text_column: int = 0,
    ) -> None:
        """Map native combo rows explicitly to their stored configuration values."""

        def read() -> Any:
            """Read the stored meaning of the selected native row."""
            index = widget.get_active()
            return values[index] if 0 <= index < len(values) else None

        def write(value: Any) -> None:
            """Select the original row so its native callback applies the value."""
            widget.set_active(values.index(value))

        def token() -> Any:
            """Capture every model row, including labels and plugin identifiers."""
            model = widget.get_model()
            return (model, tuple(tuple(row) for row in model))

        def describe(value: Any) -> str:
            """Show the native option label together with its exact stored value."""
            if value in values:
                return _("%(label)s [%(value)s]") % {
                    "label": widget.get_model()[values.index(value)][text_column],
                    "value": value,
                }
            return str(value)

        self.register(
            widget, key, label, read, write, values.__contains__, describe, token
        )

    def current_page(self) -> Gtk.Widget | None:
        """Return the current native page without inferring a config section."""
        index = self.owner.panel.get_current_page()
        return self.owner.panel.get_nth_page(index) if index >= 0 else None

    def cb_switch_page(
        self,
        notebook: Gtk.Notebook,
        page: Gtk.Widget,
        index: int,
    ) -> None:
        """Offer reset only in categories with explicitly supported controls."""
        self.button.set_sensitive(
            any(control.page is page for control in self.controls)
        )

    def cb_retire(self, widget: Gtk.Widget) -> None:
        """Retire the desk and any retained preview when its owner closes."""
        self.closed = True
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None
        self.controls.clear()

    def available(self, control: ResetControl, page: Gtk.Widget) -> bool:
        """Require the exact live page and an available original native control."""
        return (
            not self.closed
            and self.owner.window.get_visible()
            and control in self.controls
            and control.page is page
            and self.owner.panel.page_num(page) >= 0
            and control.widget.is_ancestor(page)
            and control.widget.get_visible()
            and control.widget.is_sensitive()
        )

    def capture(self, control: ResetControl, page: Gtk.Widget) -> ResetCapture | None:
        """Read detached current/default values for an actionable changed control."""
        if not self.available(control, page):
            return None
        current = deepcopy(self.manager.get(control.key))
        default = deepcopy(self.manager.get_default(control.key))
        native = deepcopy(control.read())
        if current == default or native != current or not control.accepts(default):
            return None
        return ResetCapture(control, current, default, native, control.token())

    def fresh(self, capture: ResetCapture, page: Gtk.Widget) -> bool:
        """Refuse changed controls, options, defaults or reviewed values."""
        control = capture.control
        return (
            self.current_page() is page
            and self.available(control, page)
            and self.manager.get(control.key) == capture.current
            and self.manager.get_default(control.key) == capture.default
            and control.read() == capture.native
            and control.token() == capture.token
            and control.accepts(capture.default)
        )

    def cb_open(self, button: Gtk.Button) -> None:
        """Open a selective native category review with Cancel as its default."""
        if self.closed:
            return
        if self.dialog is not None:
            self.dialog.present()
            return
        page = self.current_page()
        if page is None:
            return
        title = self.owner.panel.get_tab_label_text(page) or _("Preferences")
        dialog = Gtk.Dialog(
            title=_("Review category defaults"),
            transient_for=self.owner.window,
            destroy_with_parent=True,
        )
        self.dialog = dialog
        dialog.set_modal(True)
        dialog.set_default_size(760, 560)
        dialog.get_style_context().add_class("gramps-managed-window")
        dialog.add_button(_("Close"), Gtk.ResponseType.CLOSE)
        apply = dialog.add_button(
            _("Restore selected defaults"), Gtk.ResponseType.APPLY
        )
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        content = dialog.get_content_area()
        content.set_border_width(16)
        content.set_spacing(10)
        scope = Gtk.Label(
            label=_("Application preferences — %(category)s") % {"category": title},
            xalign=0,
        )
        scope.set_line_wrap(True)
        content.pack_start(scope, False, False, 0)
        explanation = Gtk.Label(
            label=_(
                "Select the settings to restore. Only supported, available controls "
                "whose values differ from their defaults appear. Paths, accounts, "
                "connections and custom format definitions use their own native "
                "workflows. Restart requirements on the original controls still apply."
            ),
            xalign=0,
        )
        explanation.set_line_wrap(True)
        content.pack_start(explanation, False, False, 0)
        model = Gtk.ListStore(bool, str, str, str, str, object)
        tree = Gtk.TreeView(model=model)
        tree.get_accessible().set_name(_("Settings eligible for category reset"))
        toggle = Gtk.CellRendererToggle()
        tree.append_column(Gtk.TreeViewColumn(_("Restore"), toggle, active=0))
        for heading, column in (
            (_("Setting"), 1),
            (_("Current"), 2),
            (_("Default"), 3),
            (_("Result"), 4),
        ):
            renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
            tree_column = Gtk.TreeViewColumn(heading, renderer, text=column)
            tree_column.set_resizable(True)
            tree_column.set_expand(column == 1)
            tree_column.set_max_width(260)
            tree.append_column(tree_column)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(tree)
        content.pack_start(scroll, True, True, 0)
        detail = Gtk.TextView(editable=False, cursor_visible=True)
        detail.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        detail.get_accessible().set_name(_("Full setting and reset values"))
        detail_scroll = Gtk.ScrolledWindow()
        detail_scroll.set_min_content_height(100)
        detail_scroll.add(detail)
        content.pack_start(detail_scroll, False, True, 0)
        notice = Gtk.Label(xalign=0)
        notice.set_line_wrap(True)
        content.pack_start(notice, False, False, 0)
        commands = Gtk.Box(spacing=8)
        for caption, mode in ((_("Select all"), True), (_("Clear selection"), False)):
            command = Gtk.Button(label=caption)
            command.connect("clicked", self.cb_select_all, model, apply, mode)
            commands.pack_start(command, False, False, 0)
        refresh = Gtk.Button(label=_("Refresh review"))
        commands.pack_start(refresh, False, False, 0)
        content.pack_start(commands, False, False, 0)
        toggle.connect("toggled", self.cb_toggle, model, apply)
        tree.get_selection().connect("changed", self.cb_details, detail)
        refresh.connect("clicked", self.cb_refresh, page, model, apply, notice)
        dialog.connect("response", self.cb_response, page, model, apply, notice)
        dialog.connect("destroy", self.cb_preview_destroyed)
        dialog.show_all()
        self.cb_refresh(refresh, page, model, apply, notice)

    def cb_preview_destroyed(self, dialog: Gtk.Dialog) -> None:
        """Release only the exact preview that was destroyed."""
        if self.dialog is dialog:
            self.dialog = None

    def cb_refresh(
        self,
        button: Gtk.Button,
        page: Gtk.Widget,
        model: Gtk.ListStore,
        apply: Gtk.Button,
        notice: Gtk.Label,
    ) -> None:
        """Replace the review only after a complete current-category read."""
        if self.busy:
            return
        if self.closed or self.current_page() is not page:
            apply.set_sensitive(False)
            notice.set_text(
                _("The category changed. Close this review and open it again.")
            )
            return
        captures = []
        try:
            for control in self.controls:
                if control.page is page:
                    capture = self.capture(control, page)
                    if capture is not None:
                        captures.append(capture)
            rows = [
                (
                    False,
                    item.control.label,
                    item.control.describe(item.current),
                    item.control.describe(item.default),
                    _("Ready"),
                    item,
                )
                for item in captures
            ]
        except Exception:
            LOG.exception("Could not read the native preference reset category")
            apply.set_sensitive(False)
            notice.set_text(
                _("The category could not be read. Existing settings are unchanged.")
            )
            return
        model.clear()
        for row in rows:
            model.append(row)
        apply.set_sensitive(False)
        notice.set_text(
            _("Select individual settings before restoring their defaults.")
            if rows
            else _("No supported, available setting in this category needs a reset.")
        )

    def cb_toggle(
        self,
        renderer: Gtk.CellRendererToggle,
        path: str,
        model: Gtk.ListStore,
        apply: Gtk.Button,
    ) -> None:
        """Toggle only a setting whose captured review remains actionable."""
        if self.busy:
            return
        row = model[path]
        if row[4] == _("Ready"):
            row[0] = not row[0]
        apply.set_sensitive(any(item[0] for item in model))

    def cb_select_all(
        self,
        button: Gtk.Button,
        model: Gtk.ListStore,
        apply: Gtk.Button,
        selected: bool,
    ) -> None:
        """Select or clear only unapplied rows in this captured review."""
        if self.busy:
            return
        for row in model:
            row[0] = selected and row[4] == _("Ready")
        apply.set_sensitive(any(row[0] for row in model))

    def cb_details(self, selection: Gtk.TreeSelection, detail: Gtk.TextView) -> None:
        """Expose complete plain text even when list columns are ellipsised."""
        model, iterator = selection.get_selected()
        text = ""
        if iterator is not None:
            row = model[iterator]
            capture = row[5]
            text = _(
                "%(label)s\nSetting: %(key)s\nCurrent: %(current)s\nDefault: %(default)s\nResult: %(result)s"
            ) % {
                "label": row[1],
                "key": capture.control.key,
                "current": row[2],
                "default": row[3],
                "result": row[4],
            }
        detail.get_buffer().set_text(text)

    def cb_response(
        self,
        dialog: Gtk.Dialog,
        response: int,
        page: Gtk.Widget,
        model: Gtk.ListStore,
        apply: Gtk.Button,
        notice: Gtk.Label,
    ) -> None:
        """Apply exact selected defaults and retain accurate partial outcomes."""
        if (
            dialog is None
            or self.dialog is None
            or self.busy
            or self.closed
            or self.dialog is not dialog
        ):
            return
        if response != Gtk.ResponseType.APPLY:
            dialog.destroy()
            return
        self.busy = True
        try:
            self.apply_selected(dialog, page, model, apply, notice)
        finally:
            self.busy = False

    def apply_selected(
        self,
        dialog: Gtk.Dialog,
        page: Gtk.Widget,
        model: Gtk.ListStore,
        apply: Gtk.Button,
        notice: Gtk.Label,
    ) -> None:
        """Execute one non-reentrant reset against its captured native controls."""
        selected = [row[5] for row in model if row[0] and row[4] == _("Ready")]
        if not selected:
            return
        apply.set_sensitive(False)
        try:
            if not all(self.fresh(item, page) for item in selected):
                notice.set_text(
                    _("Reviewed settings changed. Refresh and select them again.")
                )
                return
        except Exception:
            LOG.exception("Could not re-read reviewed preference defaults")
            notice.set_text(
                _("The reviewed settings could not be read. Refresh before retrying.")
            )
            return
        applied = 0
        failed = False
        for item in selected:
            row = next(row for row in model if row[5] is item)
            try:
                if not self.fresh(item, page):
                    row[4] = _("Changed; refresh required")
                    failed = True
                    break
                item.control.write(deepcopy(item.default))
                if self.closed or self.dialog is not dialog:
                    return
                actual = deepcopy(self.manager.get(item.control.key))
                if actual != item.default or item.control.read() != item.default:
                    row[4] = _("Default not applied; refresh required")
                    failed = True
                    break
                row[0] = False
                row[4] = _("Applied in this session")
                applied += 1
            except Exception:
                if self.closed or self.dialog is not dialog:
                    return
                LOG.exception(
                    "Could not restore native preference %s", item.control.key
                )
                row[4] = _("Could not finish; refresh required")
                failed = True
                break
        for row in model:
            row[0] = False
        notice.set_text(
            _(
                "%(count)d selected settings reached their defaults in this session. "
                "Close Preferences to save them using the native saving workflow."
            )
            % {"count": applied}
            + (
                "\n"
                + _(
                    "The batch stopped at a changed or unsuccessful setting. "
                    "Earlier changes remain; inspect the results and refresh "
                    "before selecting any further resets."
                )
                if failed
                else ""
            )
        )
