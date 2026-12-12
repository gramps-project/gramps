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
"""Retained, explicitly saved rich-note drafts for the native research dock."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from typing import Any
from uuid import uuid4

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError, WindowActiveError
from gramps.gen.lib import Note
from gramps.gui.editors import EditNote
from gramps.gui.utils import match_primary_mask
from gramps.gui.widgets.styledtexteditor import StyledTextEditor

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# NoteDraft
# -------------------------------------------------------------------------
class NoteDraft(Gtk.Box):
    """Keep a styled buffer alive outside the inspector's replaceable layout."""

    def __init__(self, manager: Any, note: Note) -> None:
        """Own only text changes; native metadata and references remain untouched."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.manager = manager
        self.database = manager.dbstate.db
        self.handle = note.handle
        self.baseline = note.get_styledtext().serialize()
        self.conflicted = False
        self.native_window: tuple[Gtk.Window, int] | None = None
        self.refresh_idle = 0
        self.updating = False
        self.editor = StyledTextEditor()
        self.editor.set_wrap_mode(Gtk.WrapMode.WORD)
        self.editor.set_transient_parent(manager.window)
        self.editor.set_text(note.get_styledtext())
        self.prefix = "note-draft-" + uuid4().hex
        toolbar, self.actions = self.editor.create_toolbar(
            manager.uistate.uimanager,
            manager.window,
            action_host=self,
            action_prefix=self.prefix,
        )
        toolbar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)
        self.editor.reset()
        toolbar_scroll = Gtk.ScrolledWindow()
        toolbar_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        toolbar_scroll.add(toolbar)
        tools = Gtk.Box(spacing=4)
        tools.pack_start(toolbar_scroll, True, True, 0)
        full = Gtk.Button.new_from_icon_name(
            "document-edit-symbolic", Gtk.IconSize.MENU
        )
        full.set_tooltip_text(_("Edit full note"))
        full.connect("clicked", self.cb_full_note)
        tools.pack_end(full, False, False, 0)
        self.pack_start(tools, False, False, 0)
        text_scroll = Gtk.ScrolledWindow()
        text_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        text_scroll.set_min_content_height(72)
        text_scroll.add(self.editor)
        self.pack_start(text_scroll, True, True, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(55)
        buttons = Gtk.Box(spacing=6)
        self.controls = buttons
        buttons.set_no_show_all(True)
        buttons.pack_start(self.status, True, True, 0)
        self.save_button = Gtk.Button(label=_("Save note"))
        self.save_button.get_style_context().add_class("suggested-action")
        self.save_button.connect("clicked", self.cb_save)
        discard = Gtk.Button(label=_("Discard changes"))
        discard.connect("clicked", self.cb_discard)
        for button in (self.save_button, discard):
            buttons.pack_start(button, False, False, 0)
        for child in buttons.get_children():
            child.show_all()
        self.pack_start(buttons, False, False, 0)
        self.editor.connect("key-press-event", self.cb_editor_key)
        self.editor.get_buffer().connect("changed", self.cb_changed)
        self.editor.get_buffer().connect("style-changed", self.cb_changed)
        self.editor.get_buffer().connect_after("apply-tag", self.cb_changed)
        self.editor.get_buffer().connect_after("remove-tag", self.cb_changed)
        self.connect("destroy", self.cb_destroy)
        self.refresh()

    def dirty(self) -> bool:
        """Include formatting changes when deciding whether a draft needs saving."""
        return self.editor.get_text().serialize() != self.baseline

    def current_note(self) -> Note | None:
        """Never resolve an old handle against another tree or a closed backend."""
        if self.manager.dbstate.db is not self.database or not self.database.is_open():
            return None
        try:
            return self.database.get_note_from_handle(self.handle)
        except HandleError:
            return None

    def refresh(self) -> None:
        """Refresh clean buffers while preserving dirty drafts and native ownership."""
        note = self.current_note()
        active = self.manager.uistate.gwm.get_item_from_id(self.handle)
        window = active.get_window() if active is not None else None
        if self.native_window is not None and self.native_window[0] is not window:
            self.native_window[0].disconnect(self.native_window[1])
            self.native_window = None
        if window is not None and self.native_window is None:
            self.native_window = (
                window,
                window.connect("destroy", self.cb_native_closed),
            )
        writable = note is not None and not self.database.readonly and active is None
        if note is not None:
            saved_text = note.get_styledtext().serialize()
            if not self.dirty():
                self.conflicted = False
                if saved_text != self.baseline:
                    self.baseline = saved_text
                    self.replace_text(note)
            else:
                self.conflicted = saved_text != self.baseline
        self.editor.set_editable(writable)
        self.manager.uistate.uimanager.set_actions_sensitive(self.actions, writable)
        self.editor.undo_action.set_enabled(
            writable and self.editor.textbuffer.can_undo
        )
        self.editor.redo_action.set_enabled(
            writable and self.editor.textbuffer.can_redo
        )
        self.save_button.set_sensitive(writable and self.dirty())
        readonly = note is not None and self.database.readonly
        self.controls.set_visible(
            self.dirty() or note is None or active is not None or readonly
        )
        if note is None:
            self.status.set_text(
                _("The original note is unavailable. Your draft is retained.")
            )
        elif active:
            self.status.set_text(_("This note is open in its full editor."))
        elif readonly and self.dirty():
            self.status.set_text(
                _(
                    "This tree is read-only. Your draft changes are retained; open a writable tree to edit or save."
                )
            )
        elif readonly:
            self.status.set_text(
                _("This tree is read-only. Open a writable tree to edit or save.")
            )
        elif self.conflicted:
            self.status.set_text(
                _(
                    "The saved text changed elsewhere. Your draft is retained; review the full note before replacing it."
                )
            )
        elif self.dirty():
            self.status.set_text(_("Unsaved changes — retained while navigating."))
        else:
            self.status.set_text(_("Saved note"))

    def save(self) -> bool:
        """Commit only reviewed text, preserving current metadata and native undo."""
        note = self.current_note()
        if note is None or self.database.readonly:
            self.status.set_text(
                _("Open the original writable tree before saving this draft.")
            )
            return False
        active = self.manager.uistate.gwm.get_item_from_id(self.handle)
        if active is not None:
            active._present()
            self.status.set_text(
                _("Finish editing this note in its full editor first.")
            )
            return False
        if note.get_styledtext().serialize() != self.baseline:
            self.conflicted = True
            self.status.set_text(
                _(
                    "The saved text changed elsewhere. Your draft is retained; review the full note before replacing it."
                )
            )
            return False
        self.conflicted = False
        if self.dirty():
            staged = Note.create(note.serialize())
            staged.set_styledtext(self.editor.get_text())
            with DbTxn(_("Edit Note"), self.database) as transaction:
                self.database.commit_note(staged, transaction)
            self.baseline = staged.get_styledtext().serialize()
        self.refresh()
        return True

    def confirm(self, parent: Gtk.Window | None = None) -> bool:
        """Offer Save, Discard and Cancel before an operation can abandon a draft."""
        if not self.dirty():
            return True
        readonly = self.current_note() is not None and self.database.readonly
        dialog = Gtk.MessageDialog(
            title=_("Research note"),
            transient_for=parent or self.manager.window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            text=(
                _("This tree is read-only")
                if readonly
                else _("Save changes to this research note?")
            ),
        )
        dialog.format_secondary_text(
            _(
                "Save is unavailable here. Your formatted draft remains retained. Cancel returns to the draft; Discard removes only the draft."
            )
            if readonly
            else _(
                "Save keeps the formatted text in the original note. Cancel returns to your draft."
            )
        )
        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Discard changes"), Gtk.ResponseType.REJECT)
        dialog.add_button(_("Save note"), Gtk.ResponseType.ACCEPT)
        if readonly:
            dialog.set_response_sensitive(Gtk.ResponseType.ACCEPT, False)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            return self.save()
        if response == Gtk.ResponseType.REJECT:
            self.discard()
            return True
        return False

    def discard(self) -> None:
        """Discard only this buffer, without writing or deleting a saved record."""
        self.conflicted = False
        note = self.current_note()
        if note is not None:
            self.baseline = note.get_styledtext().serialize()
            self.replace_text(note)
        else:
            # Explicit discard also clears a removed/closed record's buffer.
            blank = Note()
            self.baseline = blank.get_styledtext().serialize()
            self.replace_text(blank)
        self.refresh()

    def replace_text(self, note: Note) -> None:
        """Replace a clean buffer without reacting to partially rebuilt style tags."""
        self.updating = True
        try:
            self.editor.set_text(note.get_styledtext())
            self.editor.reset()
        finally:
            self.updating = False

    def cb_native_closed(self, window: Gtk.Window) -> None:
        """Resume after the managed editor has released its note ownership."""
        self.native_window = None
        if not self.refresh_idle:
            self.refresh_idle = GLib.idle_add(self.cb_refresh)

    def cb_refresh(self) -> bool:
        """Refresh after native window destruction completes."""
        self.refresh_idle = 0
        self.refresh()
        return False

    def cb_save(self, button: Gtk.Button) -> None:
        """Save through the guarded text transaction."""
        self.save()

    def cb_discard(self, button: Gtk.Button) -> None:
        """Require a draft decision before dropping edited text."""
        self.confirm()

    def cb_full_note(self, button: Gtk.Button) -> None:
        """Keep every original note field and reference available in EditNote."""
        if not self.confirm():
            return
        note = self.current_note()
        if note is not None:
            try:
                EditNote(self.manager.dbstate, self.manager.uistate, [], note)
            except WindowActiveError:
                pass
            self.refresh()

    def cb_changed(self, *args: Any) -> None:
        """Display unsaved status without performing an implicit database write."""
        if self.updating:
            return
        self.controls.set_visible(self.dirty())
        self.save_button.set_sensitive(self.editor.get_editable() and self.dirty())
        if self.conflicted:
            self.status.set_text(
                _(
                    "The saved text changed elsewhere. Your draft is retained; review the full note before replacing it."
                )
            )
        else:
            self.status.set_text(
                _("Unsaved changes") if self.dirty() else _("Saved note")
            )

    def cb_editor_key(self, editor: Gtk.Widget, event: Gdk.EventKey) -> bool:
        """Keep formatting and text undo local to the focused note buffer."""
        shift = event.state & Gdk.ModifierType.SHIFT_MASK
        if not match_primary_mask(
            event.state, Gdk.ModifierType.SHIFT_MASK if shift else 0
        ):
            return False
        key = Gdk.keyval_to_lower(event.keyval)
        if shift and key != Gdk.KEY_z:
            return False
        name = {
            Gdk.KEY_b: "BOLD",
            Gdk.KEY_i: "ITALIC",
            Gdk.KEY_u: "UNDERLINE",
            Gdk.KEY_z: "STRedo" if shift else "STUndo",
        }.get(key)
        if not name or self.actions.act_group is None:
            return False
        action = self.actions.act_group.lookup_action(name)
        if action is None:
            return False
        if not self.editor.get_editable() or not action.get_enabled():
            return True
        state = action.get_state()
        if state is not None:
            action.change_state(GLib.Variant.new_boolean(not state.get_boolean()))
        else:
            action.activate(None)
        return True

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Remove only this editor's uniquely scoped formatting actions."""
        if self.refresh_idle:
            GLib.source_remove(self.refresh_idle)
            self.refresh_idle = 0
        if self.native_window is not None:
            self.native_window[0].disconnect(self.native_window[1])
            self.native_window = None
        self.manager.uistate.uimanager.remove_action_group(self.actions)


# -------------------------------------------------------------------------
# NoteDrafts
# -------------------------------------------------------------------------
class NoteDrafts:
    """Retain note widgets across inspector refreshes and task switches."""

    def __init__(self, manager: Any) -> None:
        """Keep drafts local to this application window."""
        self.manager = manager
        self.drafts: list[NoteDraft] = []
        self.key_handler = manager.window.connect("key-press-event", self.cb_window_key)

    def cb_window_key(self, window: Gtk.Window, event: Gdk.EventKey) -> bool:
        """Handle focused draft shortcuts before GtkWindow activates global actions."""
        focus = window.get_focus()
        for draft in self.drafts:
            if focus is draft.editor:
                return draft.cb_editor_key(draft.editor, event)
        return False

    def get(self, note: Note) -> NoteDraft:
        """Reuse the same buffer for the same note and database instance."""
        for draft in self.drafts:
            if (
                draft.database is self.manager.dbstate.db
                and draft.handle == note.handle
            ):
                draft.refresh()
                return draft
        draft = NoteDraft(self.manager, note)
        self.drafts.append(draft)
        return draft

    def detach(self) -> None:
        """Detach retained editors before transient inspector containers are destroyed."""
        for draft in self.drafts:
            parent = draft.get_parent()
            if parent is not None:
                parent.remove(draft)

    def confirm(self, parent: Gtk.Window | None = None) -> bool:
        """Cancel a tree or application transition when any draft remains unresolved."""
        return all(draft.confirm(parent) for draft in self.drafts[:])

    def prune(self) -> None:
        """Release detached clean buffers; keep every unsaved draft recoverable."""
        for draft in self.drafts[:]:
            if draft.get_parent() is None and not draft.dirty():
                self.drafts.remove(draft)
                draft.destroy()

    def destroy(self) -> None:
        """Release widgets after the owner has resolved pending edits."""
        if self.key_handler:
            self.manager.window.disconnect(self.key_handler)
            self.key_handler = 0
        for draft in self.drafts:
            draft.destroy()
        self.drafts.clear()
