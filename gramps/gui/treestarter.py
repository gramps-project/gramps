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
"""Optional local first-person/evidence entry using complete native editors."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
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
from gramps.gen.db import DbReadBase
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError, ValidationError, WindowActiveError
from gramps.gen.lib import Citation, Person, Source, Surname
from gramps.gen.types import AnyHandle, CitationHandle, PersonHandle, SourceHandle
from gramps.gen.utils.research import CitationTarget, attach_citation_to_targets
from gramps.gui.editors import EditCitation, EditPerson, EditSource
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.mediaattachments import attachment_edit_error
from gramps.gui.selectors.selectcitation import SelectCitation
from gramps.gui.selectors.selectperson import SelectPerson

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# TreeStarterState
# -------------------------------------------------------------------------
@dataclass
class TreeStarterState:
    """Session-only saved identities; editor drafts retain their native owners."""

    database: DbReadBase
    person: PersonHandle | None = None
    source: SourceHandle | None = None
    citation: CitationHandle | None = None
    attached: bool = False
    finished: bool = False


def starter_state(manager: Any) -> TreeStarterState | None:
    """Keep a saved starter stage only while its originating tree remains open."""
    state = getattr(manager, "_tree_starter_state", None)
    if state is not None and (
        manager.dbstate.db is not state.database or not state.database.is_open()
    ):
        manager._tree_starter_state = None
        return None
    return state


# -------------------------------------------------------------------------
# TreeStarter
# -------------------------------------------------------------------------
class TreeStarter(ManagedWindow):
    """Guide independent native saves and one explicit direct-person attachment."""

    def __init__(
        self,
        manager: Any,
        navigate: Callable[[str, AnyHandle], bool],
    ) -> None:
        """Open the optional guide without creating or attaching any record."""
        self.manager = manager
        self.navigate = navigate
        state = starter_state(manager)
        database = manager.dbstate.db
        if state is None:
            error = attachment_edit_error(manager, database)
            if error:
                raise ValidationError(error)
            if database.get_number_of_people() != 0:
                raise ValidationError(_("This guide starts in a tree with no people."))
            state = TreeStarterState(database)
            manager._tree_starter_state = state
        self.state = state
        self.database = state.database
        self.live = True
        self.editor_busy = False
        self.editor_generation = 0
        self.message = _(
            "Each native editor saves separately. Closing this guide keeps any "
            "already saved person, source and citation. Evidence attachment is "
            "a separate reviewed action with native Undo."
        )
        if state.finished:
            self.message = (
                _("The guide finished with its citation attached to the person record.")
                if state.attached
                else _(
                    "The guide finished without a new evidence attachment. "
                    "Separately saved objects remain in the tree."
                )
            )
        ManagedWindow.__init__(self, manager.uistate, [], TreeStarter)
        self.set_window(
            Gtk.Dialog(title=_("Start a person and optional evidence")),
            None,
            _("Tree starter"),
        )
        self.window.set_default_size(680, 560)
        self.close_button = self.window.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.window.connect("response", self.cb_response)
        self.window.connect("destroy", self.cb_destroy)
        self.connections = [
            manager.dbstate.connect("no-database", self.cb_retire),
            manager.dbstate.connect("database-changed", self.cb_retire),
        ]
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.set_border_width(12)
        scroll.add(self.body)
        self.window.get_content_area().pack_start(scroll, True, True, 0)
        self.render()
        self.show()

    def build_menu_names(self, obj: object) -> tuple[str, str | None]:
        """Register this optional guide in the existing native window manager."""
        return (_("Tree starter"), None)

    def label(self, text: str, heading: bool = False) -> Gtk.Label:
        """Render literal recorded descriptions with wrapping and selection."""
        label = Gtk.Label(label=text, xalign=0)
        label.set_line_wrap(True)
        label.set_max_width_chars(72)
        label.set_selectable(True)
        if heading:
            label.get_style_context().add_class("gramps-person-section")
        return label

    def record(self, kind: str, handle: AnyHandle | None) -> Any:
        """Re-read a saved identity only from the guide's captured open tree."""
        if not self.live or self.manager.dbstate.db is not self.database:
            return None
        if not handle or not self.database.is_open():
            return None
        try:
            return self.database.method("get_%s_from_handle", kind)(handle)
        except HandleError:
            return None

    def available(self) -> bool:
        """Keep write actions inside a live, idle, writable original tree."""
        if not self.live or self.editor_busy or self.state.finished:
            return False
        error = attachment_edit_error(self.manager, self.database)
        if error:
            self.message = error
            self.render()
            return False
        return True

    def button(
        self,
        label: str,
        callback: Callable[..., Any],
        enabled: bool,
        *args: Any,
    ) -> None:
        """Present one explicit workflow action with its current availability."""
        button = Gtk.Button(label=label)
        button.set_sensitive(enabled)
        button.connect("clicked", callback, *args)
        self.body.pack_start(button, False, False, 0)

    def render(self) -> None:
        """Show the exact saved stage without inventing or auto-saving input."""
        if not self.live:
            return
        for child in self.body.get_children():
            child.destroy()
        writable = (
            not self.editor_busy
            and not self.state.finished
            and not (attachment_edit_error(self.manager, self.database))
        )
        self.close_button.set_sensitive(not self.editor_busy)
        self.body.pack_start(
            self.label(_("1. Save the first person"), True), False, False, 0
        )
        person = self.record("Person", self.state.person)
        if person is not None:
            self.body.pack_start(
                self.label(
                    _("Saved person: %(id)s · %(name)s")
                    % {
                        "id": person.get_gramps_id(),
                        "name": name_displayer.display(person),
                    }
                ),
                False,
                False,
                0,
            )
            self.button(
                _("Open saved person"),
                self.cb_open,
                not self.editor_busy,
                "Person",
                person.handle,
            )
        elif self.state.person:
            self.body.pack_start(
                self.label(
                    _(
                        "The saved person is unavailable. The guide will not choose a "
                        "different person or attach evidence to another record."
                    )
                ),
                False,
                False,
                0,
            )
            if not self.state.finished:
                if self.database.get_number_of_people() == 0:
                    self.button(
                        _("Create a replacement first person"),
                        self.cb_replace_person,
                        writable,
                    )
                else:
                    self.button(
                        _("Choose a saved person for this guide"),
                        self.cb_choose_person,
                        writable,
                    )
        else:
            self.body.pack_start(
                self.label(
                    _(
                        "Use the complete native Person editor for names, facts, family, "
                        "privacy and every other available detail. Nothing is created "
                        "until that editor is saved."
                    )
                ),
                False,
                False,
                0,
            )
            self.button(_("Create first person"), self.cb_create_person, writable)
            if self.database.get_number_of_people() > 0:
                self.button(
                    _("Choose a saved person for this guide"),
                    self.cb_choose_person,
                    writable,
                )
        self.body.pack_start(
            self.label(_("2. Choose optional evidence"), True), False, False, 0
        )
        self.body.pack_start(
            self.label(
                _(
                    "A source and its citations remain separate reusable records. "
                    "Create a source or choose an existing source/citation, then review "
                    "a direct attachment to this person. Names, facts and event "
                    "participations are separate evidence scopes."
                )
            ),
            False,
            False,
            0,
        )
        source = self.record("Source", self.state.source)
        citation = self.record("Citation", self.state.citation)
        if source is not None:
            self.body.pack_start(
                self.label(
                    _("Saved source: %(id)s · %(title)s")
                    % {
                        "id": source.get_gramps_id(),
                        "title": source.get_title(),
                    }
                ),
                False,
                False,
                0,
            )
            self.button(
                _("Open saved source"),
                self.cb_open,
                not self.editor_busy,
                "Source",
                source.handle,
            )
        elif self.state.source:
            self.body.pack_start(
                self.label(
                    _(
                        "The chosen source is unavailable. Open the citation's full "
                        "native editor or choose evidence again before attaching it."
                    )
                ),
                False,
                False,
                0,
            )
        if citation is not None:
            self.body.pack_start(
                self.label(
                    _("Saved citation: %(id)s · %(page)s")
                    % {
                        "id": citation.get_gramps_id(),
                        "page": citation.get_page(),
                    }
                ),
                False,
                False,
                0,
            )
            self.button(
                _("Open saved citation"),
                self.cb_open,
                not self.editor_busy,
                "Citation",
                citation.handle,
            )
        elif self.state.citation:
            self.body.pack_start(
                self.label(
                    _("The chosen citation is unavailable. Choose evidence again.")
                ),
                False,
                False,
                0,
            )
        can_evidence = writable and person is not None
        if not self.state.finished:
            self.button(_("Create source"), self.cb_create_source, can_evidence)
            self.button(
                _("Choose existing source or citation"),
                self.cb_choose_evidence,
                can_evidence,
            )
            if source is not None:
                self.button(
                    _("Create citation for this source"),
                    self.cb_create_citation,
                    can_evidence,
                )
            if citation is not None:
                self.button(
                    _("Review attachment to person record"),
                    self.cb_attach,
                    can_evidence and source is not None,
                )
            self.button(
                _("Finish without attaching evidence"),
                self.cb_skip,
                not self.editor_busy and person is not None,
            )
        self.body.pack_start(self.label(self.message), False, False, 0)
        self.body.show_all()

    def launch_editor(self, factory: Callable[[int], Any]) -> None:
        """Keep native drafts owned by their editor and prevent parallel stages."""
        self.editor_generation += 1
        generation = self.editor_generation
        self.editor_busy = True
        self.message = _(
            "Finish or cancel the open native editor to continue this guide."
        )
        self.render()
        try:
            editor = factory(generation)
            if self.live and self.editor_busy:
                editor.window.connect("destroy", self.cb_editor_closed, generation)
        except Exception as error:
            self.editor_busy = False
            self.message = _("Could not open the native editor: %s") % (
                str(error) or type(error).__name__
            )
            self.render()

    def cb_editor_closed(self, window: Gtk.Window, generation: int) -> None:
        """Release a cancelled stage; a subsequent native save callback owns advance."""
        if self.live and generation == self.editor_generation:
            self.editor_busy = False
            self.message = _(
                "The editor closed. Only separately saved records remain; "
                "no evidence attachment was performed by closing the editor."
            )
            self.render()

    def accept_callback(self, generation: int) -> bool:
        """Reject late editor results after replacement, tree changes or guide close."""
        return (
            self.live
            and generation == self.editor_generation
            and self.manager.dbstate.db is self.database
            and self.database.is_open()
        )

    def cb_create_person(self, button: Gtk.Button) -> None:
        """Start one complete native person editor only while the tree is still empty."""
        if not self.available() or self.state.person:
            return
        if self.database.get_number_of_people() != 0:
            self.message = _(
                "People were added to this tree. Use the normal Person workflow instead of creating another first person."
            )
            self.render()
            return
        person = Person()
        person.primary_name.add_surname(Surname())
        person.primary_name.set_primary_surname(0)
        self.launch_editor(
            lambda generation: EditPerson(
                self.manager.dbstate,
                self.manager.uistate,
                self.track,
                person,
                lambda saved: self.cb_person_saved(saved, generation),
            )
        )

    def cb_person_saved(self, person: Person, generation: int) -> None:
        """Advance only after the native editor saved this exact person."""
        if not self.accept_callback(generation):
            return
        saved = self.record("Person", person.handle)
        self.editor_busy = False
        if saved is not None:
            self.state.person = saved.handle
            self.message = _(
                "Person saved. Choose optional evidence, or finish without attaching it."
            )
        else:
            self.message = _(
                "The saved person could not be resolved. Inspect the tree before continuing."
            )
        self.render()

    def cb_replace_person(self, button: Gtk.Button) -> None:
        """Explicitly restart only a missing person stage, preserving saved evidence."""
        if not self.available() or self.record("Person", self.state.person) is not None:
            return
        if self.database.get_number_of_people() != 0:
            self.message = _(
                "People now exist in this tree. Choose a saved person explicitly."
            )
            self.render()
            return
        self.state.person = None
        self.cb_create_person(button)

    def cb_choose_person(self, button: Gtk.Button) -> None:
        """Recover a missing first-person stage only through explicit native selection."""
        if not self.available() or self.record("Person", self.state.person) is not None:
            return
        selected = SelectPerson(
            self.manager.dbstate, self.manager.uistate, self.track
        ).run()
        if selected is None or not self.available():
            return
        person = self.record("Person", selected.handle)
        if person is None or person.serialize() != selected.serialize():
            self.message = _(
                "The selected person changed or is unavailable. Choose again."
            )
        else:
            self.state.person = person.handle
            self.message = _(
                "Saved person explicitly selected. Any evidence still needs its own attachment review."
            )
        self.render()

    def cb_create_source(self, button: Gtk.Button) -> None:
        """Create a separate reusable source through its full native editor."""
        if not self.available() or self.record("Person", self.state.person) is None:
            return
        self.launch_editor(
            lambda generation: EditSource(
                self.manager.dbstate,
                self.manager.uistate,
                self.track,
                Source(),
                lambda saved: self.cb_source_saved(saved, generation),
            )
        )

    def cb_source_saved(self, source: Source, generation: int) -> None:
        """Keep the saved source without creating or attaching a citation automatically."""
        if not self.accept_callback(generation):
            return
        self.editor_busy = False
        saved = self.record("Source", source.handle)
        if saved is not None:
            self.state.source = saved.handle
            self.state.citation = None
            self.message = _(
                "Source saved separately. Create its citation when ready; no person attachment has been made."
            )
        else:
            self.message = _(
                "The saved source is unavailable. Inspect the source list before continuing."
            )
        self.render()

    def cb_choose_evidence(self, button: Gtk.Button) -> None:
        """Reuse a native source or citation without saving or attaching on selection."""
        if not self.available() or self.record("Person", self.state.person) is None:
            return
        selected = SelectCitation(
            self.manager.dbstate, self.manager.uistate, self.track
        ).run()
        if selected is None or not self.available():
            return
        if isinstance(selected, Source):
            saved = self.record("Source", selected.handle)
        elif isinstance(selected, Citation):
            saved = self.record("Citation", selected.handle)
        else:
            saved = None
        if saved is None or saved.serialize() != selected.serialize():
            self.message = _(
                "The selected evidence changed or is unavailable. Choose it again."
            )
        elif isinstance(saved, Source):
            self.state.source, self.state.citation = saved.handle, None
            self.message = _(
                "Existing source selected. Create a citation for its particular information when ready."
            )
        else:
            self.state.citation = saved.handle
            self.state.source = saved.get_reference_handle()
            self.message = _(
                "Existing citation selected. Review its direct attachment to this person before applying it."
            )
        self.render()

    def cb_create_citation(self, button: Gtk.Button) -> None:
        """Use the full native citation editor for the explicitly chosen source."""
        if not self.available() or self.record("Person", self.state.person) is None:
            return
        source = self.record("Source", self.state.source)
        if source is None:
            self.message = _("The chosen source is unavailable. Choose evidence again.")
            self.render()
            return
        self.launch_editor(
            lambda generation: EditCitation(
                self.manager.dbstate,
                self.manager.uistate,
                self.track,
                Citation(),
                source=source,
                callback=lambda handle: self.cb_citation_saved(handle, generation),
            )
        )

    def cb_citation_saved(self, handle: CitationHandle, generation: int) -> None:
        """Retain the citation's actual saved source, including native editor changes."""
        if not self.accept_callback(generation):
            return
        self.editor_busy = False
        citation = self.record("Citation", handle)
        if citation is not None:
            self.state.citation = handle
            self.state.source = citation.get_reference_handle()
            self.message = _(
                "Citation saved separately. Review attachment to the person record; the guide has not attached it yet."
            )
        else:
            self.message = _(
                "The saved citation is unavailable. Inspect the citation list before continuing."
            )
        self.render()

    def cb_attach(self, button: Gtk.Button) -> None:
        """Review exact saved objects before one explicit native Undo attachment."""
        if not self.available():
            return
        person = self.record("Person", self.state.person)
        citation = self.record("Citation", self.state.citation)
        source = (
            self.record("Source", citation.get_reference_handle()) if citation else None
        )
        if person is None or citation is None or source is None:
            self.message = _(
                "The person, citation or source is unavailable. Choose or review the evidence again."
            )
            self.render()
            return
        handles = (person.handle, citation.handle, source.handle)
        snapshots = tuple(
            deepcopy(record.serialize()) for record in (person, citation, source)
        )
        revision = getattr(self.database, "has_changed", None)
        dialog = Gtk.Dialog(
            title=_("Review first-person evidence"),
            transient_for=self.window,
            modal=True,
        )
        dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Attach citation to person"), Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        content = dialog.get_content_area()
        content.set_border_width(12)
        content.set_spacing(10)
        for text in (
            _("Person: %(id)s · %(name)s")
            % {"id": person.get_gramps_id(), "name": name_displayer.display(person)},
            _("Citation: %(id)s · %(page)s")
            % {"id": citation.get_gramps_id(), "page": citation.get_page()},
            _("Source: %(id)s · %(title)s")
            % {"id": source.get_gramps_id(), "title": source.get_title()},
            _(
                "Scope: the person record itself. This does not cite a name, fact, event or participation. Existing evidence is retained; a duplicate attachment is not added."
            ),
            _(
                "Person, source and citation are already saved separately. Cancelling this review keeps those objects and adds no attachment."
            ),
        ):
            content.pack_start(self.label(text), False, False, 0)
        dialog.show_all()
        try:
            response = dialog.run()
        finally:
            dialog.destroy()
        if response != Gtk.ResponseType.OK or not self.available():
            return
        current = tuple(
            self.record(kind, handle)
            for kind, handle in zip(("Person", "Citation", "Source"), handles)
        )
        if (
            self.state.person != handles[0]
            or self.state.citation != handles[1]
            or any(
                record is None or record.serialize() != snapshot
                for record, snapshot in zip(current, snapshots)
            )
        ):
            self.message = _(
                "The reviewed records changed. Review the attachment again before applying it."
            )
            self.render()
            return
        try:
            changed = attach_citation_to_targets(
                self.database,
                handles[1],
                [CitationTarget("Person", handles[0])],
                expected_revision=revision,
            )
        except (HandleError, ValidationError) as error:
            self.message = str(error)
        except Exception as error:
            LOG.warning("Tree starter evidence attachment failed", exc_info=True)
            self.message = _(
                "Attachment did not complete. Inspect the person before retrying: %s"
            ) % (str(error) or type(error).__name__)
        else:
            self.state.attached = True
            self.state.finished = True
            self.message = (
                _(
                    "Citation attached to the person record in one native Undo step. The separately saved source and citation remain reusable."
                )
                if changed
                else _(
                    "This citation was already attached to the person record. No duplicate was added."
                )
            )
        self.render()

    def cb_skip(self, button: Gtk.Button) -> None:
        """Finish the optional guide without deleting saved evidence or adding a link."""
        if (
            not self.live
            or self.editor_busy
            or self.record("Person", self.state.person) is None
        ):
            return
        self.state.finished = True
        self.message = _(
            "Guide finished without a new evidence attachment. Every separately saved person, source and citation remains in the tree."
        )
        self.render()

    def cb_open(self, button: Gtk.Button, kind: str, handle: AnyHandle) -> None:
        """Navigate only to an exact saved record still in the captured tree."""
        if not self.live or self.editor_busy or self.record(kind, handle) is None:
            return
        if not self.navigate(kind, handle):
            self.message = _(
                "The saved record could not be opened. Use its native record list when the current operation finishes."
            )
            self.render()

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Close the optional guide without interpreting closure as a save."""
        self.close()

    def close(self, *args: Any) -> bool:
        """Preserve an open native editor's unsaved work until it is resolved."""
        if self.live and self.editor_busy:
            self.message = _(
                "Finish or cancel the open native editor before closing this guide."
            )
            self.render()
            return True
        ManagedWindow.close(self, *args)
        return True

    def cb_retire(self, *args: Any) -> None:
        """Retire all saved targets and late editor callbacks at native tree close."""
        if self.live:
            self.live = False
            if getattr(self.manager, "_tree_starter_state", None) is self.state:
                self.manager._tree_starter_state = None
            ManagedWindow.close(self)

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Disconnect observers; session stages remain only in their originating tree."""
        self.live = False
        for connection in self.connections:
            self.manager.dbstate.disconnect(connection)


def show_tree_starter(
    manager: Any,
    navigate: Callable[[str, AnyHandle], bool],
) -> None:
    """Open or raise the optional full-native starter through the window manager."""
    try:
        TreeStarter(manager, navigate)
    except WindowActiveError:
        pass
