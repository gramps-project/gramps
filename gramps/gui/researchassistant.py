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
"""Research Desk panel for local, evidence-led research plans.

Building a plan reads only the captured open tree.  Creating a research
question or saving a brief opens the native Note editor prefilled; the
researcher reviews and saves it there.  Copying a brief is an explicit
clipboard action by the user — this panel sends nothing anywhere.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Callable
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase
from gramps.gen.errors import WindowActiveError
from gramps.gen.lib import Note, NoteType
from gramps.gen.types import AnyHandle, PersonHandle
from gramps.gen.utils.researchplan import (
    PRIORITY_LABELS,
    ResearchPlan,
    ResearchTask,
    build_research_plan,
    render_research_brief,
    save_research_text,
)
from gramps.gui.editors import EditNote
from gramps.gui.workspace import workspace_status

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


def choose_research_file(
    parent: Gtk.Window,
    owner: Gtk.Button,
    database: DbReadBase,
    title: str,
    filename: str,
    text: str,
    current: Callable[[], bool],
    status: Gtk.Label,
) -> None:
    """Keep the selected text tied to its visible owner until the user accepts."""
    chooser = Gtk.FileChooserDialog(
        title=title,
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
        action=Gtk.FileChooserAction.SAVE,
    )
    chooser.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
    chooser.add_button(_("_Save"), Gtk.ResponseType.ACCEPT)
    chooser.set_local_only(True)
    chooser.set_do_overwrite_confirmation(True)
    chooser.set_current_name(filename)
    chooser.set_default_response(Gtk.ResponseType.ACCEPT)

    def cb_chosen(dialog: Gtk.FileChooserDialog, response: int) -> None:
        """Retire the chooser on every path, including changed trees and errors."""
        try:
            if response != Gtk.ResponseType.ACCEPT:
                return
            destination = dialog.get_filename()
            if not destination:
                status.set_text(_("Choose a local document path."))
            elif not current():
                status.set_text(
                    _("The research details changed. Review them before saving.")
                )
            else:
                save_research_text(database, destination, text)
                status.set_text(_("Saved to %s") % destination)
        except (OSError, ValueError, RuntimeError) as error:
            status.set_text(_("The document could not be saved: %s") % error)
        finally:
            dialog.destroy()

    connection = owner.connect("destroy", lambda widget: chooser.destroy())
    chooser.connect("destroy", lambda widget: owner.disconnect(connection))
    chooser.connect("response", cb_chosen)
    chooser.show()


def _label(text: str, style: str | None = None) -> Gtk.Label:
    """Create a wrapping, selectable native label."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(52)
    label.set_selectable(True)
    if style:
        label.get_style_context().add_class(style)
    return label


def _mnemonic_label(text: str, target: Gtk.Widget) -> Gtk.Label:
    """Create a form label linked to its control for keyboard and ATK focus."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_use_underline(True)
    label.set_mnemonic_widget(target)
    return label


# -------------------------------------------------------------------------
#
# ResearchAssistant
#
# -------------------------------------------------------------------------
class ResearchAssistant(Gtk.Frame):
    """Build and present one captured person's local research plan."""

    def __init__(
        self,
        manager: Any,
        database: DbReadBase,
        person_handle: PersonHandle,
        person_label: str,
        open_record_callback: Callable[[str, AnyHandle], bool],
    ) -> None:
        """Prepare the panel for its captured tree and active person."""
        super().__init__()
        self.manager = manager
        self.database = database
        self.person_handle = person_handle
        self.person_label = person_label
        self.open_record_callback = open_record_callback
        self.plan: ResearchPlan | None = None
        self.plan_revision: int | None = None
        self._brief_dialog: Gtk.Dialog | None = None
        self._log_dialog: Gtk.Dialog | None = None
        self.get_style_context().add_class("gramps-research-assistant")
        self.set_no_show_all(True)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.set_border_width(12)
        self.add(content)
        content.pack_start(
            _label(_("Research assistant"), "gramps-person-section"), False, False, 0
        )
        content.pack_start(
            _label(
                _(
                    "Build a plan from this tree without sending data. Check each lead against original records before deciding identity."
                ),
                "dim-label",
            ),
            False,
            False,
            0,
        )
        controls = Gtk.FlowBox()
        controls.set_selection_mode(Gtk.SelectionMode.NONE)
        controls.set_homogeneous(False)
        controls.set_min_children_per_line(1)
        controls.set_max_children_per_line(3)
        controls.set_column_spacing(8)
        controls.set_row_spacing(6)
        build_text = _("Build a research plan for %s") % person_label
        build_label = Gtk.Label(label=build_text, xalign=0)
        build_label.set_ellipsize(Pango.EllipsizeMode.END)
        build_label.set_max_width_chars(38)
        self.build_button = Gtk.Button()
        self.build_button.get_style_context().add_class("suggested-action")
        self.build_button.add(build_label)
        self.build_button.get_accessible().set_name(build_text)
        self.build_button.set_tooltip_text(
            _(
                "Check recorded births, deaths, parents, events, citations, "
                "media and possible duplicates for this person."
            )
        )
        self.build_button.connect("clicked", self.cb_build)
        controls.add(self.build_button)
        self.brief_button = Gtk.Button(label=_("Preview research brief…"))
        self.brief_button.set_sensitive(False)
        self.brief_button.connect("clicked", self.cb_brief)
        controls.add(self.brief_button)
        log_button = Gtk.Button(label=_("Record a search…"))
        log_button.set_tooltip_text(
            _(
                "Stage a structured search-log entry — including a "
                "search that found nothing — as a Research note."
            )
        )
        log_button.set_sensitive(not getattr(database, "readonly", True))
        log_button.connect("clicked", self.cb_search_log)
        controls.add(log_button)
        content.pack_start(controls, False, False, 0)
        self.status = _label("")
        workspace_status(self.status)
        content.pack_start(self.status, False, False, 0)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.pack_start(self.results, False, False, 0)
        self.connect("destroy", self.cb_destroy)
        # The frame opts out of ancestor show_all so the enabled setting
        # wins; its own children must therefore be shown explicitly.
        content.show_all()
        parent = self.brief_button.get_parent()
        if parent is not None:
            parent.hide()
        self.results.hide()
        self.set_visible(bool(config.get("research-assistant.enabled")))

    def _current(self) -> bool:
        """Report whether the captured tree is still the open tree."""
        return self.manager.dbstate.db is self.database and self.database.is_open()

    def _plan_current(self) -> bool:
        """Reject stale task or brief actions after a tree edit or switch."""
        if (
            self.plan is not None
            and self._current()
            and self.plan_revision == getattr(self.database, "has_changed", None)
        ):
            return True
        self.status.set_text(
            _("The research plan changed. Build it again before continuing.")
        )
        return False

    def cb_build(self, button: Gtk.Button) -> None:
        """Build the plan for the captured person and render its tasks."""
        if self._brief_dialog is not None:
            self._brief_dialog.destroy()
        self.plan = None
        self.brief_button.set_sensitive(False)
        for child in self.results.get_children():
            child.destroy()
        if not self._current():
            self.status.set_text(_("The original family tree is no longer open."))
            return
        try:
            max_tasks = int(config.get("research-assistant.max-tasks"))
        except (TypeError, ValueError):
            max_tasks = 8
        try:
            plan = build_research_plan(
                self.database, self.person_handle, max_tasks=max(1, max_tasks)
            )
        except Exception as error:
            LOG.exception("Unable to build a research plan")
            self.status.set_text(
                _("The research plan could not be built: %s")
                % (str(error) or type(error).__name__)
            )
            return
        if plan is None:
            self.status.set_text(
                _("This person is no longer available in the open tree.")
            )
            return
        self.plan = plan
        self.plan_revision = getattr(self.database, "has_changed", None)
        self.status.set_text(
            _(
                "Citation coverage: %(cited)d of %(total)d counted recorded "
                "claims (%(percent)d%%). Coverage counts citations; it does "
                "not grade whether a cited claim is correct."
            )
            % {
                "cited": plan.coverage.cited_claims,
                "total": plan.coverage.total_claims,
                "percent": plan.coverage.percent,
            }
        )
        for conflict in plan.conflicts:
            self.results.pack_start(
                _label(
                    _("Conflict to resolve: %s") % conflict,
                    "gramps-research-conflict",
                ),
                False,
                False,
                0,
            )
        if plan.associates:
            self.results.pack_start(
                _label(
                    _("Recorded cluster (FAN): %s") % "; ".join(plan.associates[:8]),
                    "dim-label",
                ),
                False,
                False,
                0,
            )
        if not plan.tasks:
            self.results.pack_start(
                _label(
                    _(
                        "No gap was detected by these local checks. Review "
                        "the quality and independence of the existing "
                        "citations, then extend the timeline or research "
                        "siblings and associates (the FAN club)."
                    )
                ),
                False,
                False,
                0,
            )
        else:
            flow = Gtk.FlowBox()
            flow.set_selection_mode(Gtk.SelectionMode.NONE)
            flow.set_max_children_per_line(3)
            flow.set_min_children_per_line(1)
            flow.set_column_spacing(8)
            flow.set_row_spacing(8)
            flow.get_style_context().add_class("gramps-research-tasks")
            for task in plan.tasks:
                flow.add(self._task_card(task))
            self.results.pack_start(flow, False, False, 0)
        if plan.duplicate_scan_limited:
            self.results.pack_start(
                _label(
                    _(
                        "The possible-duplicate scan stopped at its local "
                        "limit, so it is not a complete duplicate check."
                    ),
                    "dim-label",
                ),
                False,
                False,
                0,
            )
        self.brief_button.set_sensitive(True)
        parent = self.brief_button.get_parent()
        if parent is not None:
            parent.show()
        self.results.show_all()

    def _task_card(self, task: ResearchTask) -> Gtk.Frame:
        """Render one suggested investigation as a wide-screen friendly card."""
        card = Gtk.Frame()
        card.get_style_context().add_class("gramps-research-task")
        card.set_size_request(300, -1)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body.set_border_width(10)
        card.add(body)
        priority = _label(
            PRIORITY_LABELS.get(task.priority, task.priority),
            f"gramps-research-priority-{task.priority}",
        )
        body.pack_start(priority, False, False, 0)
        body.pack_start(
            _label(task.title, "gramps-research-task-title"), False, False, 0
        )
        body.pack_start(_label(task.reason), False, False, 0)
        if task.suggested_records:
            body.pack_start(
                _label(
                    _("Records to try: %s") % "; ".join(task.suggested_records),
                    "dim-label",
                ),
                False,
                False,
                0,
            )
        if task.resolving_evidence:
            body.pack_start(
                _label(
                    _("Evidence that would resolve it: %s") % task.resolving_evidence,
                    "dim-label",
                ),
                False,
                False,
                0,
            )
        if task.searches:
            body.pack_start(
                _label(
                    _("Example catalogue search: %s") % task.searches[0],
                    "dim-label",
                ),
                False,
                False,
                0,
            )
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_homogeneous(False)
        actions.set_min_children_per_line(1)
        actions.set_max_children_per_line(3)
        actions.set_column_spacing(6)
        actions.set_row_spacing(4)
        if task.target_handle is not None:
            open_button = Gtk.Button(label=_("Open related record"))
            open_button.get_accessible().set_name(
                _("Open related record for %s") % task.title
            )
            open_button.connect("clicked", self.cb_open_task, task)
            actions.add(open_button)
        question_button = Gtk.Button(label=_("Create research question"))
        question_button.get_accessible().set_name(
            _("Create research question: %s") % task.title
        )
        question_button.set_sensitive(not getattr(self.database, "readonly", True))
        question_button.set_tooltip_text(
            _("Open the native To Do Note editor prefilled with this suggestion.")
        )
        question_button.connect("clicked", self.cb_create_question, task)
        actions.add(question_button)
        if task.searches:
            copy_button = Gtk.Button(label=_("Copy search"))
            copy_button.get_accessible().set_name(
                _("Copy catalogue search for %s") % task.title
            )
            copy_button.set_tooltip_text(
                _(
                    "Copy this text to paste into any catalogue or archive "
                    "search. Nothing is searched or sent from here."
                )
            )
            copy_button.connect("clicked", self.cb_copy_search, task)
            actions.add(copy_button)
        body.pack_start(actions, False, False, 0)
        return card

    def cb_copy_search(self, button: Gtk.Button, task: ResearchTask) -> None:
        """Copy one example search for the user to run in any catalogue."""
        if (
            not task.searches
            or not self._plan_current()
            or self.plan is None
            or task not in self.plan.tasks
        ):
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(task.searches[0], -1)
        clipboard.store()
        self.status.set_text(
            _(
                "Search copied. Paste it into a catalogue or archive "
                "search, then record the result — including no result — "
                "in the research question's search log."
            )
        )

    def cb_open_task(self, button: Gtk.Button, task: ResearchTask) -> None:
        """Open a task target only inside its captured tree."""
        if not self._current() or task.target_handle is None:
            self.status.set_text(_("The original family tree is no longer open."))
            return
        if not self.open_record_callback(task.target_kind, task.target_handle):
            self.status.set_text(
                _("The related record is unavailable. Refresh the desk.")
            )

    def _open_prefilled_note(self, note_type: int, text: str) -> None:
        """Open the native Note editor; the researcher reviews and saves."""
        if not self._current():
            self.status.set_text(_("The original family tree is no longer open."))
            return
        if getattr(self.database, "readonly", True):
            self.status.set_text(_("This family tree is read-only."))
            return
        note = Note()
        note.set_type(note_type)
        note.set(text)
        try:
            EditNote(
                self.manager.dbstate,
                self.manager.uistate,
                [],
                note,
                extratype=[note_type],
            )
        except WindowActiveError:
            self.status.set_text(
                _("Finish the open Note editor before creating another note.")
            )

    def cb_create_question(self, button: Gtk.Button, task: ResearchTask) -> None:
        """Prefill a To Do research question from one suggestion."""
        plan = self.plan
        if not self._plan_current() or plan is None or task not in plan.tasks:
            return
        person_line = _("Person: %(name)s [%(id)s]") % {
            "name": plan.display_name,
            "id": plan.gramps_id,
        }
        lines = [task.title, "", person_line, _("Why: %s") % task.reason]
        if task.suggested_records:
            lines.append(_("Records to try: %s") % "; ".join(task.suggested_records))
        if task.searches:
            lines.append(_("Example catalogue searches: %s") % "; ".join(task.searches))
        if task.resolving_evidence:
            lines.append(
                _("Evidence that would resolve it: %s") % task.resolving_evidence
            )
        lines.append(
            _(
                "Search log — repository | date | names/places tried | "
                "date range | result:"
            )
        )
        self._open_prefilled_note(
            NoteType.TODO, "\n".join(line for line in lines if line)
        )

    def cb_search_log(self, button: Gtk.Button) -> None:
        """Stage one structured search-log entry in the native Note editor.

        Recording a search that found nothing is as valuable as a find:
        later work can see exactly which collection, names and date
        range were already tried instead of repeating them blindly.
        """
        if not self._current():
            self.status.set_text(_("The original family tree is no longer open."))
            return
        if getattr(self.database, "readonly", True):
            self.status.set_text(_("This family tree is read-only."))
            return
        if self._log_dialog is not None:
            self._log_dialog.present()
            return
        dialog = Gtk.Dialog(
            title=_("Record a search"),
            transient_for=self.manager.window,
            modal=False,
        )
        dialog.set_default_size(560, 420)
        self._log_dialog = dialog
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        grid.set_border_width(12)
        dialog.get_content_area().pack_start(grid, True, True, 0)
        entries: dict[str, Gtk.Entry] = {}
        today = GLib.DateTime.new_now_local()
        fields = (
            (
                "repository",
                _("_Repository / catalogue"),
                "",
                _("e.g. State archives index, parish register, census"),
            ),
            (
                "date",
                _("_Date searched"),
                today.format("%Y-%m-%d") if today else "",
                _("YYYY-MM-DD"),
            ),
            (
                "names",
                _("_Names and places tried"),
                self.person_label,
                _("Name spelling variants and places searched"),
            ),
            (
                "range",
                _("Date _range covered"),
                "",
                _("e.g. 1875–1895"),
            ),
        )
        for row, (key, title, initial, placeholder) in enumerate(fields):
            entry = Gtk.Entry()
            entry.set_text(initial or "")
            entry.set_placeholder_text(placeholder)
            entry.set_hexpand(True)
            grid.attach(_mnemonic_label(title, entry), 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            entries[key] = entry
        result = Gtk.ComboBoxText()
        result.append("found", _("Found a relevant record"))
        result.append("not-found", _("Not found in this search"))
        result.append("uncertain", _("Uncertain — needs correlation"))
        result.set_active_id("not-found")
        grid.attach(_mnemonic_label(_("Re_sult"), result), 0, len(fields), 1, 1)
        grid.attach(result, 1, len(fields), 1, 1)
        notes_view = Gtk.TextView()
        notes_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        notes_view.set_accepts_tab(False)
        notes_scroll = Gtk.ScrolledWindow()
        notes_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        notes_scroll.set_shadow_type(Gtk.ShadowType.IN)
        notes_scroll.set_size_request(-1, 88)
        notes_scroll.set_hexpand(True)
        notes_scroll.set_vexpand(True)
        notes_scroll.add(notes_view)
        notes_label = _mnemonic_label(_("No_tes"), notes_view)
        notes_label.set_valign(Gtk.Align.START)
        grid.attach(notes_label, 0, len(fields) + 1, 1, 1)
        grid.attach(notes_scroll, 1, len(fields) + 1, 1, 1)
        dialog.add_button(_("Stage as Research note"), Gtk.ResponseType.ACCEPT)
        dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)

        def cb_log_response(widget: Gtk.Dialog, response: Gtk.ResponseType) -> None:
            """Open the prefilled native editor, or cancel without saving."""
            if response != Gtk.ResponseType.ACCEPT:
                widget.destroy()
                return
            result_labels = {
                "found": _("Found a relevant record"),
                "not-found": _("Not found in this search"),
                "uncertain": _("Uncertain — needs correlation"),
            }
            notes_buf = notes_view.get_buffer()
            notes_text = notes_buf.get_text(
                notes_buf.get_start_iter(), notes_buf.get_end_iter(), True
            ).strip()
            lines = [
                _("Search log — %s") % self.person_label,
                "",
                _("Repository / catalogue: %s") % entries["repository"].get_text(),
                _("Date searched: %s") % entries["date"].get_text(),
                _("Names and places tried: %s") % entries["names"].get_text(),
                _("Date range covered: %s") % entries["range"].get_text(),
                _("Result: %s") % result_labels.get(result.get_active_id() or "", ""),
                _("Notes: %s") % notes_text,
                "",
                _(
                    "A not-found result covers only this search and "
                    "collection; it is not proof that no record exists."
                ),
            ]
            widget.destroy()
            self._open_prefilled_note(NoteType.RESEARCH, "\n".join(lines))

        def cb_log_destroy(widget: Gtk.Dialog) -> None:
            """Release the retained search-log dialog."""
            self._log_dialog = None

        dialog.connect("response", cb_log_response)
        dialog.connect("destroy", cb_log_destroy)
        dialog.show_all()

    def cb_brief(self, button: Gtk.Button) -> None:
        """Preview the brief locally with explicit copy/save choices."""
        if self.plan is None or not self._plan_current():
            return
        if self._brief_dialog is not None:
            self._brief_dialog.present()
            return
        dialog = Gtk.Dialog(
            title=_("Research brief"),
            transient_for=self.manager.window,
            modal=False,
        )
        dialog.set_default_size(720, 560)
        self._brief_dialog = dialog
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        mode_row = Gtk.Box(spacing=8)
        mode = Gtk.ComboBoxText()
        mode.append("local", _("For my own use (full recorded details)"))
        shareable_allowed = bool(config.get("research-assistant.shareable-briefs"))
        if shareable_allowed:
            mode.append(
                "shareable",
                _("Shareable / AI-ready (privacy-checked, copy it yourself)"),
            )
        mode.set_active_id("local")
        mode_row.pack_start(_mnemonic_label(_("Brief _mode:"), mode), False, False, 0)
        mode_row.pack_start(mode, True, True, 0)
        box.pack_start(mode_row, False, False, 0)
        if self.plan.living_or_private:
            box.pack_start(
                _label(
                    _(
                        "This person is recorded as private or may be "
                        "living. The shareable brief withholds their "
                        "details unless living details are explicitly "
                        "enabled in Preferences."
                    ),
                    "gramps-research-conflict",
                ),
                False,
                False,
                0,
            )
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_accessible().set_name(_("Research brief preview"))
        view.set_monospace(True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(view)
        box.pack_start(scroll, True, True, 0)
        file_button = Gtk.Button(label=_("Save brief to a file…"))
        file_button.set_tooltip_text(
            _("Write this exact brief text to a file you choose.")
        )
        box.pack_start(file_button, False, False, 0)
        copy_button = dialog.add_button(_("Copy brief"), Gtk.ResponseType.APPLY)
        save_button = dialog.add_button(
            _("Save as Research note"), Gtk.ResponseType.ACCEPT
        )
        save_button.set_sensitive(not getattr(self.database, "readonly", True))
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)

        plan = self.plan

        def brief_text() -> str:
            """Recheck current privacy settings without promoting a shareable copy to local."""
            selected = mode.get_active_id()
            if selected not in ("local", "shareable") or (
                selected == "shareable"
                and not config.get("research-assistant.shareable-briefs")
            ):
                return ""
            return render_research_brief(
                plan,
                shareable=selected == "shareable",
                include_living=bool(config.get("research-assistant.include-living")),
            )

        def cb_render_brief(widget: Gtk.ComboBoxText | None = None) -> None:
            """Re-render the retained plan in the selected privacy mode."""
            view.get_buffer().set_text(brief_text() if self._plan_current() else "")

        def reviewed_text() -> str:
            """Require the exact displayed version before copying, saving or staging."""
            if (
                self._brief_dialog is not dialog
                or self.plan is not plan
                or not self._plan_current()
            ):
                return ""
            buffer = view.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            if not text or text != brief_text():
                buffer.set_text("")
                self.status.set_text(
                    _("Privacy settings changed. Reopen and review the brief.")
                )
                return ""
            return text

        def cb_brief_response(widget: Gtk.Dialog, response: Gtk.ResponseType) -> None:
            """Copy, stage as a native note, or close without sending data."""
            if response not in (Gtk.ResponseType.APPLY, Gtk.ResponseType.ACCEPT):
                widget.destroy()
                return
            text = reviewed_text()
            if not text:
                widget.destroy()
                return
            if response == Gtk.ResponseType.APPLY:
                clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
                clipboard.set_text(text, -1)
                clipboard.store()
                self.status.set_text(
                    _(
                        "Brief copied. Paste it only where you are "
                        "comfortable sharing its contents."
                    )
                )
                return
            widget.destroy()
            self._open_prefilled_note(NoteType.RESEARCH, text)

        def cb_brief_destroy(widget: Gtk.Dialog) -> None:
            """Release the retained dialog reference."""
            self._brief_dialog = None

        def cb_save_brief_file(widget: Gtk.Button) -> None:
            """Write the displayed brief only to a user-chosen local file."""
            text = reviewed_text()
            if text:
                selected = mode.get_active_id()
                choose_research_file(
                    dialog,
                    widget,
                    self.database,
                    _("Save research brief"),
                    _("research-brief.txt"),
                    text,
                    lambda: mode.get_active_id() == selected
                    and reviewed_text() == text,
                    self.status,
                )

        file_button.connect("clicked", cb_save_brief_file)
        mode.connect("changed", cb_render_brief)
        dialog.connect("response", cb_brief_response)
        dialog.connect("destroy", cb_brief_destroy)
        cb_render_brief()
        dialog.show_all()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Close any retained brief preview with the panel."""
        if self._brief_dialog is not None:
            self._brief_dialog.destroy()
            self._brief_dialog = None
        if self._log_dialog is not None:
            self._log_dialog.destroy()
            self._log_dialog = None
        self.plan = None
