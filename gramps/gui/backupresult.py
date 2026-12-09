#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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
"""Session-local recovery handoff for exact successfully generated native copies."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GObject, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
RESTORE_FORMATS = {
    "exportxml": ("im_gramps", "importxml"),
    "exportpkg": ("im_gpkg", "importgpkg"),
    "exportgedcom": ("im_gpkg", "importgpkg"),
}


# -------------------------------------------------------------------------
# SavedCopy
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class SavedCopy:
    """Retain writer-declared recovery identity, never guess it from an extension."""

    identity: Any
    writer: str
    importer_id: str
    importer_module: str
    guidance: str
    description: str
    started: datetime

    def unavailable_reason(self) -> str:
        """Require the same local file before the explicit restoration handoff."""
        from .dbloader import import_file_identity

        if import_file_identity(self.identity.path) != self.identity:
            return _(
                "This saved copy is missing or changed since it was written. "
                "Choose the current file through Restore backup to review it anew."
            )
        return ""

    def details(self) -> str:
        """Describe the exact copy and its limits without claiming recovery parity."""
        return "\n\n".join(
            (
                self.description,
                _("Recovery file: %s") % self.identity.path,
                _("Writer: %s") % self.writer,
                _("Written: %s") % self.started.strftime("%x %X"),
                self.guidance,
                _(
                    "Restore creates a separate tree through the native importer. "
                    "The current tree stays open. The imported tree is retained even "
                    "if a problem is reported; opening and inspecting it are separate "
                    "actions. A successful write is not proof of complete recovery."
                ),
            )
        )


# -------------------------------------------------------------------------
# SavedCopies
# -------------------------------------------------------------------------
class SavedCopies(GObject.GObject):
    """Keep generated-copy receipts private to the source tree's current session."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, dbstate: Any) -> None:
        """Forget private output paths at native close and replacement boundaries."""
        GObject.GObject.__init__(self)
        self.dbstate = dbstate
        self.entries: list[SavedCopy] = []
        self.dialog: SavedCopyDialog | None = None
        dbstate.connect("no-database", self.cb_clear)
        dbstate.connect("database-changed", self.cb_clear)

    def cb_clear(self, *args: Any) -> None:
        """Clear receipts without deleting, opening or altering their files."""
        self.entries.clear()
        self.emit("changed")

    def remember(
        self,
        filename: str,
        writer: str,
        guidance: str,
        description: str,
        outputs: dict[str, str] | None = None,
    ) -> tuple[SavedCopy | None, str]:
        """Capture only a successful known writer's exact declared native output."""
        from .dbloader import import_file_identity

        module = writer.removeprefix("gramps.plugins.export.")
        restoration = RESTORE_FORMATS.get(module)
        if restoration is None:
            return None, _("This exporter has no declared native restoration handoff.")
        target = (
            (outputs or {}).get("recovery", "")
            if module == "exportgedcom"
            else filename
        )
        identity = import_file_identity(target) if target else None
        if identity is None:
            return None, _("The writer's native recovery file is unavailable.")
        receipt = SavedCopy(
            identity,
            writer,
            restoration[0],
            restoration[1],
            guidance,
            description,
            datetime.now(),
        )
        self.entries.append(receipt)
        self.emit("changed")
        return receipt, ""


def saved_copies_for(dbstate: Any) -> SavedCopies:
    """Reuse the source-tree receipt owner without scanning folders or files."""
    copies = getattr(dbstate, "_native_saved_copies", None)
    if copies is None:
        copies = SavedCopies(dbstate)
        dbstate._native_saved_copies = copies
    return copies


# -------------------------------------------------------------------------
# SavedCopyDialog
# -------------------------------------------------------------------------
class SavedCopyDialog(Gtk.Dialog):
    """Inspect saved-copy limits and deliberately start separate-tree restoration."""

    def __init__(self, parent: Gtk.Window, copies: SavedCopies, manager: Any) -> None:
        """Retain explicit selection and native recovery rather than re-exporting."""
        Gtk.Dialog.__init__(
            self,
            title=_("Saved copies and recovery"),
            transient_for=parent,
            destroy_with_parent=True,
        )
        self.copies, self.manager = copies, manager
        self.receipt: SavedCopy | None = None
        self.set_default_size(780, 500)
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.connect("response", self.cb_response)
        self.connect("destroy", self.cb_destroy)
        content = self.get_content_area()
        content.set_spacing(10)
        content.set_border_width(12)
        self.choices = Gtk.ComboBoxText()
        self.choices.get_accessible().set_name(_("Generated native copy"))
        self.choices.connect("changed", self.cb_selection)
        content.pack_start(self.choices, False, False, 0)
        self.details = Gtk.TextView()
        self.details.set_editable(False)
        self.details.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.details.get_accessible().set_name(_("Saved copy and recovery limits"))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.details)
        content.pack_start(scroll, True, True, 0)
        actions = Gtk.Box(spacing=8)
        self.restore = Gtk.Button(label=_("Restore this copy into a new tree"))
        self.restore.connect("clicked", self.cb_restore)
        actions.pack_start(self.restore, False, False, 0)
        self.copy = Gtk.Button(label=_("Copy recovery details"))
        self.copy.connect("clicked", self.cb_copy)
        actions.pack_start(self.copy, False, False, 0)
        content.pack_start(actions, False, False, 0)
        self.feedback = Gtk.Label(xalign=0)
        self.feedback.set_line_wrap(True)
        self.feedback.set_selectable(True)
        content.pack_start(self.feedback, False, False, 0)
        self.changed_signal = copies.connect("changed", self.cb_copies)
        self.cb_copies(copies)

    def cb_copies(self, copies: SavedCopies) -> None:
        """Show the newest receipt or clear a retired tree's private details."""
        self.choices.remove_all()
        for index, receipt in enumerate(copies.entries):
            self.choices.append(
                str(index),
                "%s — %s"
                % (
                    receipt.started.strftime("%x %X"),
                    receipt.writer,
                ),
            )
        self.choices.set_active(len(copies.entries) - 1)
        self.cb_selection(self.choices)

    def cb_selection(self, choices: Gtk.ComboBoxText) -> None:
        """Read receipt metadata only; file identity is checked on restoration."""
        index = choices.get_active()
        self.receipt = (
            self.copies.entries[index]
            if 0 <= index < len(self.copies.entries)
            else None
        )
        self.details.get_buffer().set_text(
            self.receipt.details()
            if self.receipt is not None
            else _(
                "No generated native copies are retained for this tree session. "
                "Existing files remain available through Restore backup in the "
                "Family Tree manager. Closing this window does not delete files."
            )
        )
        self.restore.set_sensitive(self.receipt is not None)
        self.copy.set_sensitive(self.receipt is not None)
        self.feedback.set_text("")

    def cb_restore(self, button: Gtk.Button) -> None:
        """Hand one unchanged exact file into the native explicit restoration route."""
        receipt = self.receipt
        if receipt is None:
            return
        reason = receipt.unavailable_reason()
        if reason:
            self.feedback.set_text(reason)
            return
        self.manager.restore_saved_copy(receipt)

    def cb_copy(self, button: Gtk.Button) -> None:
        """Copy private recovery paths only through an explicit action."""
        if self.receipt is not None:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(
                self.receipt.details(), -1
            )
            self.feedback.set_text(_("Recovery details copied to the clipboard."))

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close inspection without restoring, deleting or modifying a copy."""
        self.destroy()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Release the receipt observer when the window closes."""
        self.copies.disconnect(self.changed_signal)
        if self.copies.dialog is self:
            self.copies.dialog = None


def show_saved_copies(parent: Gtk.Window, dbstate: Any, manager: Any) -> None:
    """Present retained native copies without scanning or restoring automatically."""
    copies = saved_copies_for(dbstate)
    if copies.dialog is None:
        copies.dialog = SavedCopyDialog(parent, copies, manager)
    copies.dialog.show_all()
    copies.dialog.present()
