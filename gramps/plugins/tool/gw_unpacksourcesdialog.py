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

"""Step 1 dialog: unpack conflated source titles.

Splits mixed titles into a repository, a source title and publication info.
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
    HeaderLabel,
    SelectableLabel,
    TableLabel,
    reports_apply_errors,
)
from gramps.plugins.tool.gwizardcitationrepairengine import (
    GWizardCitationRepairEngine,
)

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext
LOG = logging.getLogger(__name__)


# ------------------------------------------------------------
#
# UnpackSourcesDialog
#
# ------------------------------------------------------------
class UnpackSourcesDialog(Gtk.Dialog):
    """Review and unpack conflated sources.

    Each source is split into a repository, a title and publication info.
    """

    def __init__(
        self,
        title: str | None = None,
        dbstate: Any = None,
        description: str | None = None,
        transient_for: Gtk.Window | None = None,
    ) -> None:
        """Build the dialog for the database in ``dbstate``."""
        dialog_title = title or str(_("Unpack Conflated Source"))
        super().__init__(
            title=dialog_title,
            transient_for=transient_for,
            modal=True,
            destroy_with_parent=True,
        )
        self.dbstate = dbstate
        self.engine = GWizardCitationRepairEngine()
        # The engine plans the title splits and the markup/quote clean-ups,
        # the same plan Accept all hints applies.
        raw_plan = list(self.engine.plan_unpack_conflated_sources(dbstate.db))
        self.plan: list[dict[str, Any]] = []
        for item in raw_plan:
            hint_parts = []
            repo_name = item.get("repo_name", "")
            if repo_name:
                hint_parts.append(
                    _("Extract repository '{repository}'").format(repository=repo_name)
                )
            new_title = item.get("new_title", "")
            if new_title:
                hint_parts.append(
                    _("Source title to '{title}'").format(title=new_title)
                )
                hint_parts.append(
                    _("Abbreviation updated to match, if it copied the old title")
                )
            moved = item.get("moved_text", "")
            if moved:
                hint_parts.append(
                    _("Move citation detail '{detail}' to publication info").format(
                        detail=moved
                    )
                )
            reason = item.get("reason", "")
            if reason:
                hint_parts.append(_("Cleans: {reason}").format(reason=reason))
            item["hint_text"] = "\n".join(hint_parts)
            self.plan.append(item)

        self.row_targets: list[dict[str, Any]] = []
        self.set_default_size(1272, 520)

        # Action buttons in dialog action area (always visible at bottom)
        n_hints = len(self.plan)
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

        if not self.plan:
            done = SelectableLabel(label=str(_("No conflated source titles found.")))
            done.set_halign(Gtk.Align.START)
            content.add(done)
            return

        count_label = SelectableLabel(
            label=str(
                _("Conflated sources found: {number_of}").format(
                    number_of=len(self.plan)
                )
            )
        )
        count_label.set_halign(Gtk.Align.START)
        content.add(count_label)

        # Header row above the scrolled grid
        header_grid = Gtk.Grid()
        header_grid.set_column_spacing(6)
        header_grid.set_row_spacing(0)
        header_grid.set_hexpand(True)
        header_grid.set_vexpand(False)

        src_head = HeaderLabel(str(_("Source")))
        src_head.set_halign(Gtk.Align.START)
        src_head.set_hexpand(False)

        repo_head = HeaderLabel(str(_("Repository")))
        repo_head.set_halign(Gtk.Align.START)
        repo_head.set_hexpand(False)

        title_head = HeaderLabel(str(_("Source Title")))
        title_head.set_halign(Gtk.Align.START)
        title_head.set_hexpand(False)

        pub_head = HeaderLabel(str(_("Publication Info")))
        pub_head.set_halign(Gtk.Align.START)
        pub_head.set_hexpand(False)

        hint_head = HeaderLabel(str(_("Hint")))
        hint_head.set_halign(Gtk.Align.START)
        hint_head.set_hexpand(True)

        header_grid.attach(src_head, 0, 0, 1, 1)
        header_grid.attach(repo_head, 1, 0, 1, 1)
        header_grid.attach(title_head, 2, 0, 1, 1)
        header_grid.attach(pub_head, 3, 0, 1, 1)
        header_grid.attach(hint_head, 4, 0, 1, 1)
        content.add(header_grid)

        # SizeGroups to ensure each header matches the data column width
        self.column_sizegroups = [
            Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in range(5)
        ]
        self.column_sizegroups[0].add_widget(src_head)
        self.column_sizegroups[1].add_widget(repo_head)
        self.column_sizegroups[2].add_widget(title_head)
        self.column_sizegroups[3].add_widget(pub_head)
        self.column_sizegroups[4].add_widget(hint_head)

        content.pack_start(self.build_rows(self.plan), True, True, 0)

        hint_footer = SelectableLabel(
            label=str(
                _(
                    "Parse mixed text headers, extract repository entries, and "
                    "prepare fields for deduplication. Citation-style text "
                    "(page, volume, memorial ID...) taken out of a title is "
                    "preserved in the source's publication information."
                )
            )
        )
        hint_footer.set_line_wrap(True)
        hint_footer.set_halign(Gtk.Align.START)
        hint_footer.set_size_request(-1, 45)
        content.pack_start(hint_footer, False, False, 0)

    def build_rows(self, entries: list[dict[str, Any]]) -> Gtk.ScrolledWindow:
        """Build the data grid for reviewing and editing unpacked sources."""
        grid = Gtk.Grid()
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        grid.set_hexpand(True)
        grid.set_vexpand(True)

        row_index = 0
        for entry in entries:
            # Column 0: Source name & ID
            display_title = "%s (%s)" % (
                entry.get("old_title", ""),
                entry.get("gramps_id", ""),
            )
            src_label = TableLabel(
                label=display_title,
                width_chars=32,
                width_request=240,
            )
            grid.attach(src_label, 0, row_index, 1, 1)

            # Column 1: Target Repository entry (empty by default)
            repo_entry = Gtk.Entry()
            repo_entry.set_width_chars(18)
            repo_entry.set_text("")
            grid.attach(repo_entry, 1, row_index, 1, 1)

            # Column 2: Target Source Title entry (empty by default)
            title_entry = Gtk.Entry()
            # Source titles can be long enough that horizontal scrolling is
            # undesirable, so give the field extra room (was 24 chars).
            title_entry.set_width_chars(48)
            title_entry.set_text("")
            grid.attach(title_entry, 2, row_index, 1, 1)

            # Column 3: Target Publication Info entry (empty by default)
            moved_entry = Gtk.Entry()
            moved_entry.set_width_chars(18)
            moved_entry.set_text("")
            grid.attach(moved_entry, 3, row_index, 1, 1)

            # Column 4: Hint label
            hint_label = TableLabel(
                label=entry.get("hint_text", ""),
                width_chars=58,
                width_request=432,
            )
            hint_label.set_hexpand(True)
            grid.attach(hint_label, 4, row_index, 1, 1)

            if row_index == 0 and hasattr(self, "column_sizegroups"):
                self.column_sizegroups[0].add_widget(src_label)
                self.column_sizegroups[1].add_widget(repo_entry)
                self.column_sizegroups[2].add_widget(title_entry)
                self.column_sizegroups[3].add_widget(moved_entry)
                self.column_sizegroups[4].add_widget(hint_label)

            self.row_targets.append(
                {
                    "entry": entry,
                    "repo_entry": repo_entry,
                    "title_entry": title_entry,
                    "moved_entry": moved_entry,
                    "hint_label": hint_label,
                }
            )
            row_index += 1

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(300)
        scrolled.set_min_content_width(1140)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.add(grid)
        return scrolled

    def cb_accept_hints(self, _button: Gtk.Button) -> None:
        """Populate suggested values into target columns."""
        populated_count = 0
        for target in self.row_targets:
            item = target["entry"]
            repo_name = item.get("repo_name", "")
            new_title = item.get("new_title", "")
            moved_text = item.get("moved_text", "")

            changed = False
            if repo_name and not target["repo_entry"].get_text():
                target["repo_entry"].set_text(repo_name)
                changed = True
            if new_title and not target["title_entry"].get_text():
                target["title_entry"].set_text(new_title)
                changed = True
            if moved_text and not target["moved_entry"].get_text():
                target["moved_entry"].set_text(moved_text)
                changed = True

            if changed:
                populated_count += 1

        OkDialog(
            str(_("Hints accepted")),
            ngettext(
                "Filled in suggested values for {number_of} source. Review or edit "
                "them, then press Apply.",
                "Filled in suggested values for {number_of} sources. Review or edit "
                "them, then press Apply.",
                populated_count,
            ).format(number_of=populated_count),
            parent=self,
        )

    @reports_apply_errors
    def cb_apply(self, _button: Gtk.Button) -> None:
        """Apply target column data directly into source and repository records."""
        entries = [
            {
                "handle": target["entry"].get("handle"),
                "repo_name": target["repo_entry"].get_text(),
                "new_title": target["title_entry"].get_text(),
                "moved_text": target["moved_entry"].get_text(),
            }
            for target in self.row_targets
        ]
        applied_count = self.engine.apply_unpack_entries(self.dbstate.db, entries)
        abbrev_count = self.engine.last_abbreviations_updated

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
            str(_("Field Unpacking Complete")),
            ngettext(
                "Unpacked {number_of} conflated source ({abbreviations} abbreviations "
                "updated).",
                "Unpacked {number_of} conflated sources ({abbreviations} "
                "abbreviations updated).",
                applied_count,
            ).format(number_of=applied_count, abbreviations=abbrev_count),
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
