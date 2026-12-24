#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
Dialog to review and fix note issues: import debris, empty notes, notes
listed more than once on the same record, and stray whitespace.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gui.dialog import OkDialog
from gramps.plugins.tool.gwizard_mediafix_common import (
    IMPORT_NOTE_PREFIX,
    HeaderLabel,
    SelectableLabel,
    TableLabel,
    reports_apply_errors,
)
from gramps.gen.db import DbReadBase, DbTxn, DbWriteBase
from gramps.gen.errors import HandleError
from gramps.gen.types import NoteHandle
from gramps.plugins.tool.gwizardcitationshared import (
    dedupe_note_references,
    is_debris_text,
    note_text,
    repeated_note_holders,
)

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


def _repeat_hint(holders: list[dict[str, Any]]) -> str:
    """Return the hint for a note listed more than once on some records."""
    ids = ", ".join(row["gramps_id"] for row in holders[:3] if row["gramps_id"])
    if len(holders) > 3:
        ids += ", ..."
    return ngettext(
        "Listed more than once on {number_of} record: {ids} (suggest Dedupe)",
        "Listed more than once on {number_of} records: {ids} (suggest Dedupe)",
        len(holders),
    ).format(number_of=len(holders), ids=ids)


def build_note_fix_rows(db: DbReadBase) -> list[dict[str, Any]]:
    """
    Find notes with problems: import debris, empty, listed more than once on
    the same record, or padded with spaces.

    A "Records not imported into OBJE" note is never offered for purging or
    trimming: Media Fix removes it once the media file it is about is found.
    """
    rows: list[dict[str, Any]] = []
    for note in db.iter_notes():
        n_handle = NoteHandle(str(note.get_handle() or ""))
        n_gid = str(note.get_gramps_id() or "")
        raw_text = note_text(note)
        n_type = str(note.get_type()) if hasattr(note, "get_type") else "Note"

        suggested_action = ""
        suggested_text = ""
        hint_text = ""
        problem = None
        action_code = ""

        stripped = raw_text.strip()
        is_media_note = stripped.startswith(IMPORT_NOTE_PREFIX)
        if not stripped:
            # Empty note
            suggested_action = _("Purge")
            suggested_text = _("[Purge note]")
            hint_text = _("Empty note (suggest Purge)")
            problem = "empty"
            action_code = "purge"
        elif is_debris_text(stripped) and not is_media_note:
            # Automated migration/export debris note
            suggested_action = _("Purge")
            suggested_text = _("[Purge note]")
            hint_text = _("Import debris / migration log (suggest Purge)")
            problem = "debris"
            action_code = "purge"
        elif holders := repeated_note_holders(db, n_handle):
            # The same record lists the note more than once (a merge shared
            # one note for two incoming notes with the same text). Dedupe
            # also trims the note's whitespace, if it has any.
            suggested_action = _("Dedupe")
            suggested_text = stripped if raw_text != stripped else ""
            hint_text = _repeat_hint(holders)
            problem = "repeated"
            action_code = "dedupe"
        elif raw_text != stripped and not is_media_note:
            # Leading or trailing whitespace
            suggested_action = _("Trim")
            suggested_text = stripped
            hint_text = _("Leading/trailing whitespace (suggest Trim)")
            problem = "whitespace"
            action_code = "trim"

        if not problem:
            continue

        display_lines = [
            f"{n_gid} ({n_type})",
            (
                stripped[:160] + ("..." if len(stripped) > 160 else "")
                if stripped
                else _("(empty)")
            ),
        ]

        rows.append(
            {
                "note_handle": n_handle,
                "gramps_id": n_gid,
                "note_type": n_type,
                "raw_text": raw_text,
                "display_text": "\n".join(display_lines),
                "suggested_action": suggested_action,
                "suggested_text": suggested_text,
                "hint_text": hint_text,
                "problem": problem,
                "action_code": action_code,
            }
        )

    # Sort by problem type, then Gramps ID
    rows.sort(key=lambda r: (r["problem"] != "debris", r["gramps_id"]))
    return rows


# ------------------------------------------------------------
#
# NotesFixDialog
#
# ------------------------------------------------------------
class NotesFixDialog(Gtk.Dialog):
    """Review and fix notes: current text, target text box, hint, Accept and Apply."""

    def __init__(
        self,
        title: str | None = None,
        dbstate: Any = None,
        description: str | None = None,
        transient_for: Gtk.Window | None = None,
    ) -> None:
        """Build the dialog for the database in ``dbstate``."""
        dialog_title = title or str(_("Fix Notes"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.dbstate = dbstate
        self.rows = build_note_fix_rows(dbstate.db)
        self.row_targets: list[dict[str, Any]] = []
        self.set_default_size(1400, 520)

        # Action buttons in dialog action bar (always visible at bottom)
        n_hints = len(self.rows)
        self.accept_button = Gtk.Button(
            label=_("Accept hints ({number_of})").format(number_of=n_hints)
        )
        self.accept_button.set_sensitive(n_hints > 0)
        self.accept_button.connect("clicked", self.cb_accept_hints)
        self.add_action_widget(self.accept_button, Gtk.ResponseType.NONE)

        self.apply_button = Gtk.Button(label=str(_("Apply")))
        self.apply_button.set_sensitive(n_hints > 0)
        self.apply_button.connect("clicked", self.cb_apply)
        self.add_action_widget(self.apply_button, Gtk.ResponseType.NONE)

        self.add_button(str(_("_Close")), Gtk.ResponseType.CLOSE)

        content = self.get_content_area()
        content.set_border_width(12)
        content.set_spacing(6)

        if not self.rows:
            done = SelectableLabel(label=str(_("No note problems found.")), wrap=False)
            content.add(done)
            return

        count_label = SelectableLabel(
            label=str(
                _("Problem notes found: {number_of}").format(number_of=len(self.rows))
            ),
            wrap=False,
        )
        content.add(count_label)

        # Header row above the scrolled grid
        header_grid = Gtk.Grid()
        header_grid.set_column_spacing(6)
        header_grid.set_row_spacing(0)
        header_grid.set_hexpand(True)
        header_grid.set_vexpand(False)

        from_head = HeaderLabel(str(_("Note")))
        from_head.set_halign(Gtk.Align.START)
        from_head.set_hexpand(False)

        action_head = HeaderLabel(str(_("Action")))
        action_head.set_halign(Gtk.Align.START)
        action_head.set_hexpand(False)

        to_head = HeaderLabel(str(_("Note")))
        to_head.set_halign(Gtk.Align.START)
        to_head.set_hexpand(False)

        hint_head = HeaderLabel(str(_("Hint")))
        hint_head.set_halign(Gtk.Align.START)
        hint_head.set_hexpand(True)

        header_grid.attach(from_head, 0, 0, 1, 1)
        header_grid.attach(action_head, 1, 0, 1, 1)
        header_grid.attach(to_head, 2, 0, 1, 1)
        header_grid.attach(hint_head, 3, 0, 1, 1)
        content.add(header_grid)

        # SizeGroups ensuring header columns match data columns below
        self.column_sizegroups = [
            Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(4)
        ]
        self.column_sizegroups[0].add_widget(from_head)
        self.column_sizegroups[1].add_widget(action_head)
        self.column_sizegroups[2].add_widget(to_head)
        self.column_sizegroups[3].add_widget(hint_head)

        content.pack_start(self.build_rows(self.rows), True, True, 0)

        desc_text = (
            description
            if description is not None
            else str(
                _(
                    "Remove import debris and empty notes, list each note only "
                    "once per record, trim whitespace, and merge citations "
                    "this makes identical."
                )
            )
        )
        hint_footer = SelectableLabel(
            label=f"{desc_text} "
            + str(
                _(
                    "Press 'Accept hints' to populate suggested changes into "
                    "the target columns, edit any values as needed, then press 'Apply'."
                )
            )
        )
        hint_footer.set_size_request(-1, 45)
        content.pack_start(hint_footer, False, False, 0)

    def build_rows(self, entries: list[dict[str, Any]]) -> Gtk.ScrolledWindow:
        """Build the data grid for reviewing and editing notes."""
        grid = Gtk.Grid()
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        grid.set_hexpand(True)
        grid.set_vexpand(True)

        row_index = 0
        for entry in entries:
            # Column 0: From (Current Note) - Label
            from_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            from_box.set_size_request(320, -1)
            lines = entry.get("display_text", "").splitlines()
            l1 = TableLabel(label=lines[0] if len(lines) > 0 else "")
            l1.set_max_width_chars(42)
            from_box.pack_start(l1, False, False, 0)

            l2 = TableLabel(label=lines[1] if len(lines) > 1 else "")
            l2.set_max_width_chars(42)
            from_box.pack_start(l2, False, False, 0)

            grid.attach(from_box, 0, row_index, 1, 1)

            # Column 1: To (Action) - Entry (empty by default)
            action_entry = Gtk.Entry()
            action_entry.set_width_chars(12)
            action_entry.set_text("")
            grid.attach(action_entry, 1, row_index, 1, 1)

            # Column 2: To (New Text) - Entry (empty by default)
            text_entry = Gtk.Entry()
            text_entry.set_width_chars(32)
            text_entry.set_text("")
            grid.attach(text_entry, 2, row_index, 1, 1)

            # Column 3: Hint - Label
            hint_label = TableLabel(label=entry.get("hint_text", ""))
            hint_label.set_size_request(240, -1)
            hint_label.set_max_width_chars(32)
            grid.attach(hint_label, 3, row_index, 1, 1)

            if row_index == 0 and hasattr(self, "column_sizegroups"):
                self.column_sizegroups[0].add_widget(from_box)
                self.column_sizegroups[1].add_widget(action_entry)
                self.column_sizegroups[2].add_widget(text_entry)
                self.column_sizegroups[3].add_widget(hint_label)

            self.row_targets.append(
                {
                    "entry": entry,
                    "action_entry": action_entry,
                    "text_entry": text_entry,
                    "hint_label": hint_label,
                }
            )
            row_index += 1

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(300)
        scrolled.set_min_content_width(1200)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.add(grid)
        return scrolled

    def cb_accept_hints(self, _button: Gtk.Button) -> None:
        """Populate suggested values into target textboxes."""
        populated_count = 0
        for target in self.row_targets:
            item = target["entry"]
            sug_action = item.get("suggested_action", "")
            sug_text = item.get("suggested_text", "")

            changed = False
            if sug_action and not target["action_entry"].get_text():
                target["action_entry"].set_text(sug_action)
                changed = True
            if sug_text and not target["text_entry"].get_text():
                target["text_entry"].set_text(sug_text)
                changed = True

            if changed:
                populated_count += 1

        OkDialog(
            str(_("Hints accepted")),
            ngettext(
                "Filled in suggested actions for {number_of} note. Review or edit "
                "them, then press Apply.",
                "Filled in suggested actions for {number_of} notes. Review or edit "
                "them, then press Apply.",
                populated_count,
            ).format(number_of=populated_count),
            parent=self,
        )

    @reports_apply_errors
    def cb_apply(self, _button: Gtk.Button) -> None:
        """Apply target column data directly into note records in the database."""
        applied_count = 0
        with DbTxn(_("Fix Notes"), self.dbstate.db) as trans:
            for target in self.row_targets:
                item = target["entry"]
                if apply_note_fix(
                    self.dbstate.db,
                    trans,
                    NoteHandle(str(item.get("note_handle") or "")),
                    action=target["action_entry"].get_text(),
                    new_text=target["text_entry"].get_text(),
                    raw_text=item.get("raw_text", ""),
                ):
                    applied_count += 1
            merged_count = (
                merge_identical_citations(self.dbstate.db, trans)
                if applied_count
                else 0
            )

        if applied_count == 0:
            OkDialog(
                str(_("Nothing to apply")),
                str(
                    _(
                        "No target values entered. Press 'Accept hints' or type "
                        "values into the target columns first."
                    )
                ),
                parent=self,
            )
            return

        OkDialog(
            str(_("Note fixes applied")),
            notes_fix_summary(applied_count, merged_count),
            parent=self,
        )

    def show_dialog(self) -> None:
        """Display the modal dialog until user explicitly closes it."""
        self.show_all()
        while True:
            resp = self.run()
            if resp in (
                Gtk.ResponseType.CLOSE,
                Gtk.ResponseType.CANCEL,
                Gtk.ResponseType.DELETE_EVENT,
            ):
                break
        self.destroy()


def apply_note_fix(
    db: DbWriteBase,
    trans: Any,
    note_handle: NoteHandle,
    action: str = "",
    new_text: str = "",
    raw_text: str = "",
) -> bool:
    """Purge, dedupe, trim or rewrite one note; the one implementation for all callers.

    ``action`` is ``purge``, ``dedupe`` or ``trim``, or the translated
    Purge/Dedupe/Trim text the dialog shows (any case). A purge detaches the
    note from every object that uses it, then deletes it. A dedupe makes
    every record list the note only once; new text, if given, is applied
    too. Returns True if the note or a record using it was changed, or the
    note was removed.
    """
    act = (action or "").strip().lower()
    if act == str(_("Purge")).lower():
        act = "purge"
    elif act == str(_("Dedupe")).lower():
        act = "dedupe"
    elif act == str(_("Trim")).lower():
        act = "trim"
    new_text = (new_text or "").strip()
    if not act and not new_text:
        return False
    purge_texts = {"[purge note]", str(_("[Purge note]")).lower()}
    try:
        note = db.get_note_from_handle(note_handle)
    except HandleError:
        note = None
    if note is None:
        return False
    if act == "purge" or new_text.lower() in purge_texts:
        for class_name, parent_handle in list(db.find_backlink_handles(note_handle)):
            getter = getattr(db, "get_%s_from_handle" % class_name.lower(), None)
            commit = getattr(db, "commit_%s" % class_name.lower(), None)
            if getter and commit:
                parent = getter(parent_handle)
                if parent is not None:
                    parent.remove_handle_references("Note", [note_handle])
                    commit(parent, trans)
        db.remove_note(note_handle, trans)
        return True
    changed = False
    if act == "dedupe":
        changed = dedupe_note_references(db, trans, note_handle) > 0
    if new_text and new_text != raw_text:
        note.set(new_text)
        db.commit_note(note, trans)
        return True
    if act == "trim":
        note.set(str(note.get() or "").strip())
        db.commit_note(note, trans)
        return True
    return changed


def merge_identical_citations(db: DbWriteBase, trans: Any) -> int:
    """
    Merge citations that note fixes have made identical.

    Unpack Conflated Citation merges exact duplicate citations, but it runs
    before Fix Notes. A citation listing its note twice, or carrying an
    import-debris note, doesn't match its otherwise identical twin until
    Fix Notes removes the extra link or the debris. This runs the same
    merge again, so only citations that match in every field are merged.
    Returns the number of citations merged away.
    """
    from gramps.plugins.tool.gwizardcitationrepairengine import (
        GWizardCitationRepairEngine,
    )

    return GWizardCitationRepairEngine().reuse_exact_citations(db, trans)


def notes_fix_summary(changed: int, merged: int = 0) -> str:
    """Return the summary shown after notes were fixed."""
    text = ngettext(
        "Fixed or removed {number_of} note.",
        "Fixed or removed {number_of} notes.",
        changed,
    ).format(number_of=changed)
    if merged:
        text += " " + ngettext(
            "Merged {number_of} citation that became identical.",
            "Merged {number_of} citations that became identical.",
            merged,
        ).format(number_of=merged)
    return text


def auto_fix_notes(db: DbWriteBase) -> tuple[int, int]:
    """Accept every hint and apply it in one transaction (one undo).

    Returns the number of notes changed or removed, and the number of
    citations merged because the fixes made them identical.
    """
    changed = 0
    merged = 0
    with DbTxn(_("Fix Notes"), db) as trans:
        for row in build_note_fix_rows(db):
            if apply_note_fix(
                db,
                trans,
                row["note_handle"],
                # Fixed codes, not the translated button text.
                action=row["action_code"],
                new_text=(
                    row["suggested_text"] if row["action_code"] == "dedupe" else ""
                ),
                raw_text=row["raw_text"],
            ):
                changed += 1
        if changed:
            merged = merge_identical_citations(db, trans)
    return changed, merged
