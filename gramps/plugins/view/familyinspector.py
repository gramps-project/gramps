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

"""Person inspector for the native Family Tree workspace."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import logging
from collections.abc import Set
from typing import TYPE_CHECKING, Any, Callable

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import displayer as dates
from gramps.gen.db import DbReadBase, DbTxn
from gramps.gen.display.name import displayer
from gramps.gen.display.place import displayer as places
from gramps.gen.errors import ValidationError
from gramps.gen.fs import lifecycle
from gramps.gen.fs.hints import review_history
from gramps.gen.lib import Person
from gramps.gen.types import CitationHandle, PersonHandle, SourceHandle
from gramps.gen.utils.hints import HintSettings, fingerprint
from gramps.gen.utils.research import catalogue_history
from gramps.gui.dialog import WarningDialog
from gramps.gui.fs.session import get_active_session
from gramps.gui.hintscreening import HintQueue, ReviewPage, queue_state
from gramps.gui.integrationstatus import linked_familysearch_id
from gramps.gui.recordsearch import BranchFile, RecordSearch
from gramps.gui.recordworkspace import person_avatar, person_evidence, person_lifespan
from gramps.plugins.view.personworkspace import PersonWorkspaceView, read_record

if TYPE_CHECKING:
    from .familyworkspace import FamilyGraph

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# FamilyInspector
# -------------------------------------------------------------------------
class FamilyInspector(PersonWorkspaceView):
    """Inspect a chart member independently of the active navigation record."""

    inspector: Gtk.ScrolledWindow
    chart_sections: tuple[Gtk.Widget, ...]
    branch_file: BranchFile
    layout_mode: str
    selected_handle: PersonHandle | None
    anchor: PersonHandle | None
    chart_database: DbReadBase | None
    name_drafts: dict[PersonHandle, tuple[tuple, str, str]]
    lead_handles: set[PersonHandle]
    lead_labels: dict[PersonHandle, set[str]]
    review_idle: int
    lead_page: ReviewPage | None = None
    lead_epoch: int | None = None
    catalogue_page: ReviewPage | None = None
    deferred_handles: set[PersonHandle]
    graph: "FamilyGraph"
    positions: dict[PersonHandle, tuple[int, int, int, int]]
    list_cards: dict[PersonHandle, Gtk.Button]
    person_cards: dict[PersonHandle, Gtk.Button]
    render_graph: Callable[[], None]
    render_text: Callable[[], None]

    @property
    def reading_evidence(self) -> bool:
        """Make the shared inspector available as a popover while this panel is open."""
        return bool(getattr(self, "selected_handle", None))

    def cb_pane_size(self, pane: Gtk.Paned, allocation: Any) -> None:
        """Dock details below the tree when there is no room beside it."""
        orientation = (
            Gtk.Orientation.HORIZONTAL
            if allocation.width >= 720
            else Gtk.Orientation.VERTICAL
        )
        if pane.get_orientation() != orientation:
            pane.set_orientation(orientation)
            pane.set_property("position-set", False)
        self.inspector.set_size_request(
            (
                min(480, max(330, allocation.width // 3))
                if orientation == Gtk.Orientation.HORIZONTAL
                else -1
            ),
            (
                min(420, max(180, allocation.height // 2))
                if orientation == Gtk.Orientation.VERTICAL
                else -1
            ),
        )

    def cb_expand_inspector(self, button: Gtk.ToggleButton) -> None:
        """Make room for comparisons without remounting a search or losing focus."""
        expanded = button.get_active()
        for section in self.chart_sections:
            section.set_no_show_all(expanded)
            section.set_visible(not expanded)
        title = _("Show family tree") if expanded else _("Expand person details")
        button.set_tooltip_text(title)
        button.get_accessible().set_name(title)
        button.set_image(
            Gtk.Image.new_from_icon_name(
                "view-restore-symbolic" if expanded else "view-fullscreen-symbolic",
                Gtk.IconSize.MENU,
            )
        )

    def cb_person_link(self, button: Gtk.Button | None, handle: PersonHandle) -> None:
        """Retarget the inspector without adding a navigation entry or redrawing the chart."""
        if self.dbstate.db is not self.chart_database or handle not in self.positions:
            return
        previous = self.selected_handle
        self.selected_handle = handle
        self.mark_selection(previous)
        self.render_inspector()
        self.inspector.get_vadjustment().set_value(0)

    def mark_selection(self, previous: PersonHandle | None) -> None:
        """Expose the selection visually in both chart and list."""
        for buttons in (self.person_cards, getattr(self, "list_cards", {})):
            if previous is not None and previous in buttons:
                buttons[previous].get_style_context().remove_class(
                    "gramps-tree-selected"
                )
            if self.selected_handle is not None and self.selected_handle in buttons:
                buttons[self.selected_handle].get_style_context().add_class(
                    "gramps-tree-selected"
                )

    def close_inspector(self, button: Gtk.Button | None = None) -> None:
        """Return screen space and keyboard focus to the selected card."""
        previous = self.selected_handle
        self.selected_handle = None
        self.mark_selection(previous)
        self.render_inspector()
        cards = self.list_cards if self.layout_mode == "list" else self.person_cards
        if previous is not None and previous in cards:
            cards[previous].grab_focus()

    def render_inspector(self) -> None:
        """Replace the previous person's widgets, including any account-bound review controls."""
        shared = getattr(self.uistate.viewmanager, "workspace_inspector", None)
        if shared is not None and self.uistate.viewmanager.active_page is self:
            shared.cb_visibility()
        child = self.inspector.get_child()
        if child:
            child.destroy()
        for section in self.chart_sections:
            if section.get_no_show_all():
                section.set_no_show_all(False)
                section.show()
        db = self.chart_database
        if db is None or db is not self.dbstate.db:
            self.inspector.hide()
            return
        person = read_record(db, "Person", self.selected_handle)
        if person is None:
            self.inspector.hide()
            return
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_border_width(12)
        heading = Gtk.Box(spacing=8)
        heading.pack_start(
            self.text(_("Selected person"), "gramps-tree-role"), True, True, 0
        )
        close = Gtk.Button.new_from_icon_name(
            "window-close-symbolic", Gtk.IconSize.MENU
        )
        close.set_tooltip_text(_("Close person details"))
        close.set_size_request(44, 44)
        close.get_accessible().set_name(_("Close person details"))
        close.connect("clicked", self.close_inspector)
        heading.pack_end(close, False, False, 0)
        expand = Gtk.ToggleButton()
        expand.set_size_request(44, 44)
        expand.set_always_show_image(True)
        self.cb_expand_inspector(expand)
        expand.connect("toggled", self.cb_expand_inspector)
        heading.pack_end(expand, False, False, 0)
        body.pack_start(heading, False, False, 0)
        identity = Gtk.Box(spacing=10)
        identity.pack_start(person_avatar(person, 46, db), False, False, 0)
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for value, style in (
            (displayer.display(person), "gramps-person-section"),
            (person_lifespan(db, person, compact=True), "gramps-caption"),
        ):
            label = self.text(value, style)
            label.set_max_width_chars(22)
            names.pack_start(label, False, False, 0)
        identity.pack_start(names, True, True, 0)
        body.pack_start(identity, False, False, 0)
        branch = Gtk.Button(label=_("Explore this branch"))
        branch.set_size_request(-1, 44)
        branch.connect("clicked", self.cb_explore_branch, db, person.handle)
        branch.set_sensitive(person.handle != self.anchor)
        body.pack_start(branch, False, False, 0)
        tabs = Gtk.Notebook()
        tabs.set_scrollable(True)
        tabs.get_style_context().add_class("gramps-inspector-tabs")
        sections = [
            ("details", _("Details")),
            ("sources", _("Sources")),
            ("leads", _("Leads")),
            ("records", _("Records")),
        ]
        for key, title in sections:
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            page.set_border_width(5)
            page.set_name(key)
            tabs.append_page(page, Gtk.Label(label=title))
        body.pack_start(tabs, False, False, 0)
        self.inspector.add(body)
        body.show_all()
        self.inspector.get_child().show()
        self.inspector.show()
        index = next(
            (i for i, (key, _) in enumerate(sections) if key == self.inspector_tab), 0
        )
        tabs.set_current_page(index)
        self.cb_inspect_tab(tabs, tabs.get_nth_page(index), index, db, person.handle)
        tabs.connect("switch-page", self.cb_inspect_tab, db, person.handle)

    def cb_explore_branch(
        self, button: Gtk.Button, database: DbReadBase, handle: PersonHandle
    ) -> None:
        """Change the native active record only on explicit branch navigation."""
        if (
            self.selected_handle == handle
            and self.dbstate.db is database
            and read_record(database, "Person", handle)
        ):
            self.change_active(handle)

    def cb_inspect_tab(
        self,
        tabs: Gtk.Notebook,
        page: Gtk.Box,
        index: int,
        database: DbReadBase,
        handle: PersonHandle,
    ) -> None:
        """Load evidence and research only for the displayed person."""
        if self.dbstate.db is not database or self.selected_handle != handle:
            return
        person = read_record(database, "Person", handle)
        if not person:
            return
        self.inspector_tab = page.get_name()
        for section in tabs.get_children():
            if section is not page and section.get_name() == "records":
                for child in section.get_children():
                    child.destroy()
        for child in page.get_children():
            child.destroy()
        if self.inspector_tab == "details":
            self.inspector_details(page, person)
        elif self.inspector_tab == "sources":
            _events, citations, sources = person_evidence(database, person)
            page.pack_start(
                self.text(_("Recorded evidence"), "gramps-person-section"),
                False,
                False,
                0,
            )
            if not citations:
                page.pack_start(
                    self.text(
                        _(
                            "No citations attached to this person or their recorded family events."
                        )
                    ),
                    False,
                    False,
                    0,
                )
            groups: tuple[tuple[str, Set[SourceHandle | CitationHandle]], ...] = (
                ("Source", sources),
                ("Citation", citations),
            )
            for kind, refs in groups:
                if refs:
                    page.pack_start(
                        self.detail_links(
                            database, [(kind, ref) for ref in sorted(refs)]
                        ),
                        False,
                        False,
                        0,
                    )
        elif self.inspector_tab == "records":
            search = RecordSearch(
                self.dbstate,
                self.uistate,
                person=handle,
                on_decision=self.read_catalogue_leads,
                branch=self.branch_file,
            )
            search.set_border_width(0)
            search.get_accessible().set_name(
                _("Compare records with %s") % displayer.display(person)
            )
            page.pack_start(search, False, False, 0)
        else:
            self.inspector_leads(page, person)
        page.show_all()

    def inspector_details(self, page: Gtk.Box, person: Person) -> None:
        """Keep a reversible inline name draft and the complete native editor together."""
        db, handle = self.chart_database, person.handle
        if db is None or db is not self.dbstate.db:
            return
        page.pack_start(
            self.text(_("Primary name"), "gramps-person-section"), False, False, 0
        )
        current = person.get_primary_name()
        draft = self.name_drafts.get(handle)
        entry = Gtk.Entry()
        entry.set_width_chars(14)
        entry.set_hexpand(True)
        entry.set_text(draft[1] if draft else current.get_first_name())
        field = Gtk.Label.new_with_mnemonic(_("_Given names"))
        field.set_xalign(0)
        field.set_mnemonic_widget(entry)
        page.pack_start(field, False, False, 0)
        page.pack_start(entry, False, False, 0)
        status = self.text("", "gramps-caption")
        save = Gtk.Button(label=_("Save name"))
        discard = Gtk.Button(label=_("Discard"))
        controls = Gtk.Box(spacing=4)
        controls.pack_start(save, True, True, 0)
        controls.pack_start(discard, False, False, 0)
        page.pack_start(controls, False, False, 0)
        page.pack_start(status, False, False, 0)
        baseline = draft[0] if draft else current.serialize()
        original = draft[2] if draft else current.get_first_name()
        entry.set_editable(not db.readonly)

        def cb_changed(widget: Gtk.Entry) -> None:
            """Remember unsaved text only in this open tree and for this person."""
            if self.chart_database is not db or self.selected_handle != handle:
                return
            dirty = widget.get_text() != original
            if dirty:
                self.name_drafts[handle] = (baseline, widget.get_text(), original)
            else:
                self.name_drafts.pop(handle, None)
            save.set_sensitive(
                dirty and not db.readonly and current.serialize() == baseline
            )
            discard.set_sensitive(dirty)
            status.set_text(
                _("This family tree is read-only.")
                if db.readonly
                else (
                    _("The saved name changed. Discard to reload it.")
                    if dirty and current.serialize() != baseline
                    else _("Unsaved name for this person") if dirty else ""
                )
            )

        def cb_discard(button: Gtk.Button) -> None:
            """Reload the latest saved name for this record."""
            if self.dbstate.db is db and self.selected_handle == handle:
                self.name_drafts.pop(handle, None)
                self.render_inspector()

        entry.connect("changed", cb_changed)
        cb_changed(entry)
        discard.connect("clicked", cb_discard)
        save.connect("clicked", self.cb_save_name, db, handle)
        page.pack_start(
            self.editor_button(person, _("Edit all person details…")), False, False, 0
        )
        page.pack_start(self.relationship_actions(person), False, False, 0)
        for title, ref in (
            (_("Birth"), person.get_birth_ref()),
            (_("Death"), person.get_death_ref()),
        ):
            event = read_record(db, "Event", ref.ref) if ref else None
            if event:
                summary = " · ".join(
                    filter(
                        None,
                        (
                            title,
                            dates.display(event.get_date_object()),
                            places.display_event(db, event),
                        ),
                    )
                )
                page.pack_start(self.text(summary), False, False, 0)
                page.pack_start(
                    self.editor_button(event, _("Edit shared event…")), False, False, 0
                )

    def cb_save_name(
        self, button: Gtk.Button, db: DbReadBase, handle: PersonHandle
    ) -> None:
        """Commit only the given names of the re-read person, with native undo."""
        if self.selected_handle != handle or self.dbstate.db is not db:
            return
        blocker = self.detail_edit_blocker(db)
        person = read_record(db, "Person", handle)
        draft = self.name_drafts.get(handle)
        if not person or not draft:
            return
        if not blocker and draft[0] != person.get_primary_name().serialize():
            blocker = _(
                "The saved name changed. Discard the draft and review the current record."
            )
        if blocker:
            WarningDialog(_("Name was not saved"), blocker, parent=self.uistate.window)
            return
        try:
            with DbTxn(
                _("Edit given names: %s") % displayer.display(person), db
            ) as transaction:
                person.get_primary_name().set_first_name(draft[1])
                db.commit_person(person, transaction)
        except Exception as error:
            LOG.exception("Could not save given names")
            WarningDialog(
                _("Name was not saved"), str(error), parent=self.uistate.window
            )
            return
        self.name_drafts.pop(handle, None)
        self.goto_handle(self.anchor)

    def inspector_leads(self, page: Gtk.Box, person: Person) -> None:
        """Distinguish local research questions from provider records and possible relatives."""
        db, handle = self.dbstate.db, person.handle
        if config.get("research-assistant.enabled"):
            plan = Gtk.Button(label=_("Open local research plan…"))
            plan.connect("clicked", self.cb_research_plan, handle)
            page.pack_start(plan, False, False, 0)
        session = get_active_session()
        fsid = linked_familysearch_id(self.dbstate, handle)
        search = Gtk.Button(label=_("Find a FamilySearch profile…"))
        search.set_sensitive(
            bool(
                session
                and session.logged
                and config.get("familysearch.enable")
                and not db.readonly
            )
        )
        search.connect(
            "clicked",
            self.cb_search_profile,
            db,
            handle,
            session,
            getattr(session, "authorization_epoch", None),
        )
        page.pack_start(search, False, False, 0)
        if (
            fsid
            and session
            and session.logged
            and config.get("familysearch.enable")
            and not db.readonly
        ):
            menu = Gtk.Menu()
            for kind, title in (
                ("parents", _("Possible parents")),
                ("spouses", _("Possible partners")),
                ("children", _("Possible children")),
            ):
                item = Gtk.MenuItem(label=title)
                item.connect(
                    "activate",
                    self.cb_find_relatives,
                    db,
                    handle,
                    fsid,
                    session,
                    session.authorization_epoch,
                    kind,
                )
                menu.append(item)
            menu.show_all()
            find = Gtk.MenuButton(label=_("Find relatives on FamilySearch"))
            find.set_popup(menu)
            page.pack_start(find, False, False, 0)
        queue = HintQueue(
            self.dbstate,
            self.uistate,
            person=handle,
            on_change=self.cb_local_review_changed,
        )
        page.pack_start(queue, False, False, 0)
        page.pack_start(self.provider_connections(person), False, False, 0)

    def cb_search_profile(
        self,
        button: Gtk.Button,
        db: DbReadBase,
        handle: PersonHandle,
        session: Any,
        epoch: int | None,
    ) -> None:
        """Open the provider search only from a current, writable person record."""
        from gramps.gui.fs.actions import find_profile_for_review

        if (
            self.selected_handle == handle
            and not self.detail_edit_blocker(db)
            and session
            and session is get_active_session()
            and session is not None
            and session.logged
            and session.authorization_epoch == epoch
            and config.get("familysearch.enable")
        ):
            find_profile_for_review(self.dbstate, self.uistate, handle, session)
            self.cb_queue_changed()

    def cb_find_relatives(
        self,
        item: Gtk.MenuItem,
        db: DbReadBase,
        handle: PersonHandle,
        fsid: str,
        session: Any,
        epoch: int,
        kind: str,
    ) -> None:
        """Recheck provider identity and exact tree before opening native relative review."""
        from gramps.gui.fs.actions import (
            import_children,
            import_parents,
            import_spouses,
        )

        if (
            self.selected_handle != handle
            or self.detail_edit_blocker(db)
            or session is not get_active_session()
            or session is None
            or not session.logged
            or session.authorization_epoch != epoch
            or not config.get("familysearch.enable")
            or linked_familysearch_id(self.dbstate, handle) != fsid
        ):
            return
        person = read_record(db, "Person", handle)
        if person:
            try:
                lifecycle.bind_context(session, db)
            except ValidationError as error:
                WarningDialog(
                    _("FamilySearch connection"), str(error), parent=self.uistate.window
                )
                return
            {
                "parents": import_parents,
                "spouses": import_spouses,
                "children": import_children,
            }[kind](
                self.dbstate, self.uistate, [], person, session, self.uistate.window
            )
            self.cb_queue_changed()

    def read_chart_leads(self) -> None:
        """Read a bounded local journal page for visible relatives without fetching."""
        self.cancel_chart_leads()
        self.lead_handles.clear()
        self.lead_labels = {}
        self.deferred_handles = set()
        self.read_catalogue_leads()
        session = get_active_session()
        if not (
            self.chart_database is not None
            and self.graph.rows
            and session
            and session.logged
            and config.get("familysearch.enable")
        ):
            return
        try:
            history = review_history(self.chart_database, session)
            if history.enabled():
                people: set[str] = {
                    handle for row in self.graph.rows.values() for handle in row
                }
                self.lead_epoch = session.authorization_epoch
                self.lead_page = ReviewPage(history, 100, people, self.cb_chart_leads)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            LOG.warning("Could not read chart review indicators")

    def cancel_chart_leads(self) -> None:
        """Retire the current journal read before replacing or destroying the graph."""
        if self.catalogue_page is not None:
            self.catalogue_page.cancel()
            self.catalogue_page = None
        if self.lead_page is not None:
            self.lead_page.cancel()
            self.lead_page = None
        self.lead_epoch = None

    def read_catalogue_leads(self) -> None:
        """Read local deferrals independently of FamilySearch and without a request."""
        if self.catalogue_page is not None:
            self.catalogue_page.cancel()
            self.catalogue_page = None
        database = self.chart_database
        if (
            database is None
            or database is not self.dbstate.db
            or not database.is_open()
            or not self.graph.rows
        ):
            return
        try:
            history = catalogue_history(database)
            if history:
                people = {
                    fingerprint(handle)
                    for row in self.graph.rows.values()
                    for handle in row
                }
                self.catalogue_page = ReviewPage(
                    history, 100, people, self.cb_catalogue_leads
                )
        except (OSError, RuntimeError, TypeError, ValueError):
            LOG.warning("Could not read local catalogue indicators")

    def cb_catalogue_leads(self, page: ReviewPage) -> None:
        """Show only still-deferred review decisions for this exact visible tree."""
        if page is not self.catalogue_page:
            return
        self.catalogue_page = None
        database = self.chart_database
        if (
            database is None
            or database is not self.dbstate.db
            or not database.is_open()
        ):
            return
        try:
            history = catalogue_history(database)
            if not history or history.scope != page.scope:
                return
            pending = {
                entry["person"]
                for entry in page.entries or ()
                if entry["actions"] and entry["actions"][-1]["action"] == "deferred"
            }
            handles = (
                {
                    handle
                    for row in self.graph.rows.values()
                    for handle in row
                    if fingerprint(handle) in pending
                }
                if pending
                else set()
            )
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            LOG.warning("Could not display local catalogue indicators")
            return
        if handles != self.deferred_handles:
            self.deferred_handles = handles
            self.render_graph()
            if self.layout_mode == "list":
                self.render_text()

    def cb_chart_leads(self, page: ReviewPage) -> None:
        """Apply badges only to the same branch, tree and authorisation epoch."""
        if page is not self.lead_page:
            return
        self.lead_page = None
        session = get_active_session()
        if (
            not page.entries
            or self.chart_database is None
            or self.chart_database is not self.dbstate.db
            or not self.chart_database.is_open()
            or not session
            or not session.logged
            or session.authorization_epoch != self.lead_epoch
            or not config.get("familysearch.enable")
        ):
            return
        try:
            history = review_history(self.chart_database, session)
            if history.scope != page.scope or not history.enabled():
                return
            settings = HintSettings.current()
            leads = set()
            labels: dict[PersonHandle, set[str]] = {}
            for entry in page.entries:
                action, hidden = queue_state(entry, settings)
                if not hidden and action in {"pending", "deferred", "reopened"}:
                    handle = PersonHandle(entry["person"])
                    leads.add(handle)
                    versions = entry["versions"]
                    outcome = versions[-1].get("outcome", "") if versions else ""
                    label = {
                        "possible": _("Possible match"),
                        "recommended": _("Recommended match to review"),
                    }.get(outcome, _("Hint to review"))
                    labels.setdefault(handle, set()).add(label)
        except (KeyError, OSError, TypeError, ValueError):
            LOG.warning("Could not display chart review indicators")
            return
        if leads:
            self.lead_handles = leads
            self.lead_labels = labels
            self.render_graph()
            if self.layout_mode == "list":
                self.render_text()

    def cb_local_review_changed(self) -> None:
        """Update the chart's review badges after explicit local feedback."""
        self.read_chart_leads()
        self.render_graph()
        if self.layout_mode == "list":
            self.render_text()

    def cb_queue_changed(self) -> None:
        """Refresh account-bound contents on the GTK thread."""
        if not self.review_idle:
            self.review_idle = GLib.idle_add(self.cb_refresh_scope)

    def cb_refresh_scope(self) -> bool:
        """Retire stale review controls before reusing the chart."""
        self.review_idle = 0
        if self.chart_database is self.dbstate.db:
            self.cb_local_review_changed()
            self.render_inspector()
        return False
