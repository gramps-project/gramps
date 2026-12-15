#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026 Gramps developers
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
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Native screening preferences and explanations beside incoming comparisons."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from dataclasses import fields
import logging
from threading import Event, Thread
from weakref import WeakMethod, ref

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Atk, GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.config import config
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.hints import (
    HintHistory,
    HintRecord,
    HintSettings,
    LABELS,
    CLAIM_LABELS,
    local_record,
    screen_hints,
    visible_hint,
)
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.fs.hints import review_history
from gramps.gen.fs.recordhints import (
    HistoricalHint,
    HistoricalHintRequest,
    TreeMatch,
    TreeMatchRequest,
    hints_enabled,
    require_hint_scope,
)
from gramps.gen.fs import lifecycle
from gramps.gen.types import PersonHandle
from gramps.gui.fs.session import get_active_session
from gramps.gui.recordsearch import comparison_board
from gramps.gui.workspace import cb_workspace_pair

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)
_JOURNAL_READERS = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="review-history"
)

REVIEW_ACTIONS = {
    "pending": _("Pending review"),
    "applied": _("Applied to my local tree"),
    "failed": _("Local application failed"),
    "rejected": _("Not this person"),
    "reopened": _("Reopened for review"),
    "deferred": _("Review later"),
    "ignored": _("Ignored"),
}


# -------------------------------------------------------------------------
# HistoricalHints
# -------------------------------------------------------------------------
class HistoricalHints(Gtk.Box):
    """Transient, approval-gated FamilySearch matches, separate from local hints."""

    def __init__(
        self, dbstate: Any, uistate: Any, handle: PersonHandle, pid: str
    ) -> None:
        """Capture the exact linked person and account, without making a request."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dbstate, self.uistate = dbstate, uistate
        self.database, self.session = dbstate.db, get_active_session()
        self.epoch = getattr(self.session, "authorization_epoch", -1)
        self.generation = lifecycle.generation
        self.handle, self.pid = handle, pid
        self.closed = False
        self.pending: Event | None = None
        self.tree_matches = False
        self.start = Gtk.Button(label=_("Check FamilySearch record hints"))
        self.duplicates = Gtk.Button(label=_("Find possible duplicates"))
        self.clear = Gtk.Button(label=_("Clear results"))
        self.clear.set_no_show_all(True)
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        actions.connect("size-allocate", cb_workspace_pair, 760)
        for action in (self.start, self.duplicates, self.clear):
            action.set_size_request(-1, 44)
            caption = action.get_child()
            caption.set_line_wrap(True)
            caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            actions.pack_start(action, True, True, 0)
        self.start.connect("clicked", self.cb_fetch)
        self.duplicates.connect("clicked", self.cb_fetch)
        self.clear.connect("clicked", self.cb_clear)
        self.pack_start(actions, False, False, 0)
        self.enable_actions()
        self.status = label(
            _(
                "Choose an approved lookup. Only the linked ID is sent, not your local names or events."
            )
        )
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.pack_start(self.status, False, False, 0)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.results, False, False, 0)
        self.observer = lifecycle.observe(self.cb_account)
        self.history = uistate.get_history("Person")
        self.subscription = (
            self.history.connect("active-changed", self.cb_expired)
            if self.history
            else None
        )
        self.signals = [
            dbstate.connect(signal, self.cb_expired)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy)

    def enable_actions(self) -> None:
        """An approved record hint application need not have tree matching access."""
        self.start.set_sensitive(hints_enabled(self.session))
        self.duplicates.set_sensitive(hints_enabled(self.session, tree_matches=True))

    def discard_results(self) -> None:
        """Invalidate callbacks before removing any sensitive result widgets."""
        if self.pending:
            self.pending.set()
        self.pending = None
        for child in self.results.get_children():
            child.destroy()
        self.clear.hide()

    def cb_clear(self, button: Gtk.Button) -> None:
        """Stop a lookup or remove its results without recording a decision."""
        stopped = self.pending is not None
        self.discard_results()
        if self.current():
            self.enable_actions()
            self.status.set_text(
                _("Lookup stopped.") if stopped else _("Results cleared.")
            )
            (self.duplicates if self.tree_matches else self.start).grab_focus()

    def cb_account(self) -> None:
        """Discard any pending operation immediately on session invalidation."""
        if self.pending:
            self.pending.set()
        GLib.idle_add(self.cb_expired)

    def cb_expired(self, *args: Any) -> bool:
        """Remove stale links and never rebind them to another identity."""
        if not self.closed:
            self.discard_results()
            self.start.set_sensitive(False)
            self.duplicates.set_sensitive(False)
            self.status.set_text(
                _("Selection or account changed. Refresh Connections.")
            )
        return False

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Detach all callbacks and prevent display after tree closure."""
        self.closed = True
        if self.pending:
            self.pending.set()
        lifecycle.unobserve(self.observer)
        if self.history and self.subscription is not None:
            self.history.disconnect(self.subscription)
        for signal in self.signals:
            self.dbstate.disconnect(signal)

    def current(self) -> bool:
        """Recheck the account, mapping and review permissions before every use."""
        if (
            not self.closed
            and self.generation == lifecycle.generation
            and self.database is self.dbstate.db
            and self.session is not None
            and self.session is get_active_session()
            and self.handle == self.uistate.get_active("Person")
        ):
            try:
                require_hint_scope(
                    self.database,
                    self.handle,
                    self.pid,
                    self.session,
                    self.epoch,
                    tree_matches=self.tree_matches,
                )
                return True
            except Exception:
                LOG.debug("FamilySearch hint scope could not be verified")
        self.cb_expired()
        return False

    def cb_fetch(self, button: Gtk.Button) -> None:
        """Perform one deliberate lookup with no refresh or sign-in side effects."""
        if (
            self.pending
            or self.closed
            or self.session is None
            or not button.get_sensitive()
        ):
            return
        self.discard_results()
        self.tree_matches = button is self.duplicates
        if not self.current():
            return
        try:
            operation = TreeMatchRequest if self.tree_matches else HistoricalHintRequest
            request = operation.prepare(
                self.database, self.handle, self.pid, self.session, self.epoch
            )
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.status.set_text(_("Check FamilySearch access and tree permissions."))
            return
        token = self.pending = Event()
        self.start.set_sensitive(False)
        self.duplicates.set_sensitive(False)
        self.clear.set_label(_("Cancel lookup"))
        self.clear.show()
        self.status.set_text(_("Requesting up to 20 pending matches…"))
        owner = ref(self)

        def cb_ready(hints: tuple[HistoricalHint | TreeMatch, ...], error: str) -> bool:
            """Resolve only the panel that initiated this lookup."""
            panel = owner()
            if (
                panel
                and token is panel.pending
                and not token.is_set()
                and panel.current()
            ):
                panel.pending = None
                panel.enable_actions()
                panel.clear.set_label(_("Clear results"))
                panel.clear.set_visible(bool(hints))
                if panel.tree_matches:
                    panel.show_candidates(
                        tuple(item for item in hints if isinstance(item, TreeMatch)),
                        error,
                    )
                else:
                    panel.show_hints(
                        tuple(
                            item for item in hints if isinstance(item, HistoricalHint)
                        ),
                        error,
                    )
            return False

        def fetch() -> None:
            """Keep all database, configuration and widget access on GTK."""
            try:
                matches = request.fetch(token)
            except ValidationError as failure:
                GLib.idle_add(cb_ready, (), str(failure))
            except Exception:
                GLib.idle_add(cb_ready, (), _("FamilySearch hint service unavailable."))
            else:
                GLib.idle_add(cb_ready, matches, "")

        try:
            Thread(target=fetch, daemon=True).start()
        except RuntimeError:
            self.discard_results()
            self.enable_actions()
            self.status.set_text(_("Could not start FamilySearch lookup."))

    def show_candidates(self, candidates: tuple[TreeMatch, ...], error: str) -> None:
        """Offer one comparison at a time without storing or linking a profile."""
        if error or not candidates:
            self.status.set_text(
                error or _("No duplicate profiles eligible for display on this page.")
            )
            return
        self.status.set_text(
            _(
                "Review up to 20 suggestions. Private, living and uncertain profiles are omitted. No merge or link is made."
            )
        )
        selector = Gtk.ComboBoxText()
        selector.set_size_request(-1, 44)
        selector.get_accessible().set_name(_("Possible duplicate profile"))
        for renderer in selector.get_cells():
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_property("max-width-chars", 32)
        for index, item in enumerate(candidates, 1):
            selector.append_text(
                _("%(number)d of %(count)d · %(person)s")
                % {
                    "number": index,
                    "count": len(candidates),
                    "person": item.record.names[0],
                }
            )
        self.results.pack_start(selector, False, False, 0)
        detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.results.pack_start(detail, False, False, 0)
        selector.connect("changed", self.cb_candidate, detail, candidates)
        self.results.show_all()
        selector.set_active(0)

    def cb_candidate(
        self,
        selector: Gtk.ComboBoxText,
        detail: Gtk.Box,
        candidates: tuple[TreeMatch, ...],
    ) -> None:
        """Re-read the local side for the selected, still-authorised comparison."""
        index = selector.get_active()
        if (
            selector.get_parent() is not self.results
            or not self.tree_matches
            or not self.current()
        ):
            return
        for child in detail.get_children():
            child.destroy()
        if not 0 <= index < len(candidates):
            return
        try:
            person = self.database.get_person_from_handle(self.handle)
            if not person:
                self.cb_expired()
                return
            local = local_record(self.database, person)
        except (HandleError, OSError, ValueError, TypeError, KeyError):
            self.cb_expired()
            return
        candidate = candidates[index]
        summary = _("Linked profile: %(linked)s · Suggestion: %(candidate)s") % {
            "linked": self.pid,
            "candidate": candidate.record.identifier,
        }
        if candidate.confidence is not None:
            summary += " · " + _("Provider confidence: %d/5") % candidate.confidence
        detail.pack_start(label(summary), False, False, 0)
        detail.pack_start(comparison_board(local, candidate.record), False, False, 0)
        detail.pack_start(
            label(
                _(
                    "Compare dates and places before reviewing these IDs on FamilySearch. Similar names are not proof of identity."
                )
            ),
            False,
            False,
            0,
        )
        detail.show_all()

    def show_hints(self, hints: tuple[HistoricalHint, ...], error: str) -> None:
        """Show collection and provider confidence without displaying record details."""
        if error or not hints:
            self.status.set_text(error or _("No pending record hints returned."))
            return
        self.status.set_text(
            _("Pending hints shown: %d (limit 20). Check the original on FamilySearch.")
            % len(hints)
        )
        for hint in hints:
            caption = hint.collection
            if hint.confidence is not None:
                caption += " · " + _("Provider confidence: %d/5") % hint.confidence
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.get_style_context().add_class("gramps-person-card")
            card.pack_start(label(caption), False, False, 0)
            actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            actions.connect("size-allocate", cb_workspace_pair, 640)
            for view, title in (
                ("recordDetails", _("Review record")),
                ("sourceLinker", _("Compare on FamilySearch")),
            ):
                url = hint.review_url.replace(
                    "view=recordDetails", "view=" + view
                ).replace("view=sourceLinker", "view=" + view)
                link = Gtk.LinkButton.new_with_label(url, title)
                link.set_size_request(-1, 44)
                link.get_child().set_line_wrap(True)
                link.get_accessible().set_name(
                    _("%(action)s: %(collection)s")
                    % {"action": title, "collection": hint.collection}
                )
                link.connect("activate-link", self.cb_review)
                actions.pack_start(link, True, True, 0)
            card.pack_start(actions, False, False, 0)
            self.results.pack_start(card, False, False, 0)
        self.results.show_all()

    def cb_review(self, link: Gtk.LinkButton) -> bool:
        """Prevent the default browser action for any stale review link."""
        return (
            self.tree_matches
            or not link.is_ancestor(self.results)
            or not self.current()
        )


def queue_state(entry: dict[str, Any], settings: HintSettings) -> tuple[str, bool]:
    """Use the same review and visibility decisions on the chart and in its queue."""
    actions = [item["action"] for item in entry["actions"]]
    action = actions[-1] if actions else "pending"
    identity = [item for item in actions if item in {"rejected", "reopened"}]
    if identity and identity[-1] == "rejected":
        action = "rejected"
    hidden = entry["dismissed"]
    if entry["versions"]:
        hidden = hidden or not visible_hint(
            entry["versions"][-1], settings, dismissed=hidden
        )
    return action, hidden


# -------------------------------------------------------------------------
# ReviewPage
# -------------------------------------------------------------------------
class ReviewPage:
    """Read a cancellable local page without moving GTK or a tree to a worker."""

    def __init__(
        self,
        history: HintHistory,
        limit: int,
        people: set[str] | None,
        notify: Callable[["ReviewPage"], None],
    ) -> None:
        """Bind delivery weakly to one queue or chart generation."""
        self.cancelled = Event()
        self.scope = history.scope
        self.notify = WeakMethod(notify)
        self.entries: list[dict[str, Any]] | None = None
        self.more = False
        self.future = _JOURNAL_READERS.submit(self.read, history, limit, people)

    def cancel(self) -> None:
        """Skip queued work and suppress delivery even after a read completes."""
        self.cancelled.set()
        self.future.cancel()

    def read(self, history: HintHistory, limit: int, people: set[str] | None) -> None:
        """Read only local receipts, never tree objects or session credentials."""
        try:
            self.entries, self.more = history.entries(
                limit, people=people, cancelled=self.cancelled
            )
        except Exception:
            LOG.warning("Could not load local review history")
        if not self.cancelled.is_set():
            GLib.idle_add(self.cb_ready)

    def cb_ready(self) -> bool:
        """Resolve the owner on GTK, not on the file worker."""
        notify = self.notify()
        if notify is not None and not self.cancelled.is_set():
            notify(self)
        return False


def _queue_actions() -> Gtk.FlowBox:
    """Stack local review actions rather than clipping them at narrow widths."""
    actions = Gtk.FlowBox()
    actions.set_selection_mode(Gtk.SelectionMode.NONE)
    actions.set_min_children_per_line(1)
    actions.set_max_children_per_line(4)
    actions.set_row_spacing(6)
    actions.set_column_spacing(6)
    return actions


def _queue_button(title: str) -> Gtk.Button:
    """Make the full action name readable at high text scales."""
    button = Gtk.Button(label=title)
    button.set_size_request(-1, 44)
    caption = button.get_child()
    caption.set_line_wrap(True)
    caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return button


# -------------------------------------------------------------------------
# HintQueue
# -------------------------------------------------------------------------
class HintQueue(Gtk.Box):
    """Show already retrieved leads and receipts without background discovery."""

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        activity: bool = False,
        *,
        person: str | None = None,
        on_change: Any = None,
    ) -> None:
        """Keep every action bound to its rendered database and authorisation."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dbstate, self.uistate, self.activity = dbstate, uistate, activity
        self.database, self.session = dbstate.db, get_active_session()
        self.person = person
        self.on_change = on_change
        self.epoch = getattr(self.session, "authorization_epoch", None)
        self.limit = 30
        self.filter = "all" if activity else "pending"
        self.scope_idle = 0
        self.closed = False
        self.feedback = ""
        self.pending: ReviewPage | None = None
        self.page: ReviewPage | None = None
        self.scope_observer = lifecycle.observe(self.cb_scope_changed)
        self.tree_signals = [
            dbstate.connect(signal, self.cb_tree_changed)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("destroy", self.cb_destroy_queue)
        self.refresh()

    def cb_scope_changed(self) -> None:
        """Marshal provider lifetime changes to GTK without polling or fetching."""
        if not self.closed and not self.scope_idle:
            self.scope_idle = GLib.idle_add(self.cb_scope_idle)

    def cb_scope_idle(self) -> bool:
        """Remove stale account data before any new action is offered."""
        self.scope_idle = 0
        if not self.closed:
            self.refresh()
        return False

    def cb_tree_changed(self, *args: Any) -> None:
        """Clear old-tree identity labels synchronously at a database boundary."""
        if not self.closed:
            self.refresh()

    def cb_destroy_queue(self, widget: Gtk.Widget) -> None:
        """Retire pending callbacks and subscriptions with their rendered queue."""
        if getattr(self, "closed", True):
            return
        self.closed = True
        self.retire_page()
        lifecycle.unobserve(self.scope_observer)
        for signal in self.tree_signals:
            self.dbstate.disconnect(signal)
        if self.scope_idle:
            GLib.source_remove(self.scope_idle)
            self.scope_idle = 0

    def retire_page(self) -> None:
        """Drop the previous account's local entries before rebuilding controls."""
        if self.pending is not None:
            self.pending.cancel()
        self.pending = self.page = None

    def current(self) -> bool:
        """Reject controls retained across a tree or account switch."""
        session = get_active_session()
        return bool(
            not self.closed
            and self.dbstate.db is self.database
            and self.dbstate.is_open()
            and session is self.session
            and session
            and session.logged
            and session.authorization_epoch == self.epoch
            and config.get("familysearch.enable")
        )

    def refresh(self) -> None:
        """Read only this account's local journal; display failures explicitly."""
        self.retire_page()
        if self.closed:
            return
        for child in self.get_children():
            child.destroy()
        self.pack_start(
            label(
                _("Local integration activity")
                if self.activity
                else _("Hint review queue")
            ),
            False,
            False,
            0,
        )
        if self.feedback:
            self.pack_start(label(self.feedback), False, False, 0)
        if not self.current():
            self.pack_start(
                label(
                    _(
                        "Open a tree and sign in to FamilySearch to view its account-bound "
                        "reviews. Refresh this workspace after changing tree or account."
                    )
                ),
                False,
                False,
                0,
            )
            self.show_all()
            return
        history = review_history(self.database, self.session)
        try:
            enabled = history.enabled()
            self.connection_allowed = history.connected()
            control = Gtk.CheckButton(label=_("Show reviews for this tree and account"))
            control.set_size_request(-1, 44)
            control.get_child().set_line_wrap(True)
            control.get_child().set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            control.set_active(enabled)
            control.connect("toggled", self.cb_enable)
            self.pack_start(control, False, False, 0)
            self.pack_start(
                label(
                    _(
                        "Only items already opened through native comparison and import "
                        "appear here. This queue sends no identifying data and performs "
                        "no background searches. Pausing it keeps review history."
                    )
                ),
                False,
                False,
                0,
            )
            if not enabled:
                self.show_all()
                return
            controls = _queue_actions()
            choice = Gtk.ComboBoxText()
            choice.set_size_request(-1, 44)
            for renderer in choice.get_cells():
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            for key, title in (
                ("pending", _("Pending and deferred")),
                ("all", _("All reviews")),
                ("rejected", _("Not this person")),
                ("applied", _("Applied locally")),
                ("failed", _("Failed")),
                ("hidden", _("Hidden or dismissed")),
            ):
                choice.append(key, title)
            choice.set_active_id(self.filter)
            choice.get_accessible().set_name(_("Filter local integration reviews"))
            choice.connect("changed", self.cb_filter)
            controls.add(choice)
            refresh = _queue_button(_("Refresh local history"))
            refresh.connect("clicked", self.cb_refresh)
            controls.add(refresh)
            self.pack_start(controls, False, False, 0)
            self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            self.pack_start(self.results, False, False, 0)
            loading = label(_("Reading local review history…"))
            loading.get_accessible().set_role(Atk.Role.STATUSBAR)
            self.results.pack_start(loading, False, False, 0)
            self.pending = ReviewPage(
                history,
                self.limit,
                {self.person} if self.person else None,
                self.cb_loaded,
            )
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            self.retire_page()
            self.show_error()
        self.show_all()

    def show_error(self) -> None:
        """Provide a local retry without treating a storage failure as zero leads."""
        self.pack_start(
            label(
                _(
                    "Local review history could not be read. Existing files were retained."
                )
            ),
            False,
            False,
            0,
        )
        retry = _queue_button(_("Retry local history"))
        retry.connect("clicked", self.cb_refresh)
        self.pack_start(retry, False, False, 0)

    def cb_loaded(self, page: ReviewPage) -> None:
        """Only display entries for the current account, tree and enabled queue."""
        if self.pending is not page or self.closed:
            return
        self.pending = None
        if not self.current():
            self.refresh()
            return
        try:
            history = review_history(self.database, self.session)
            if history.scope != page.scope or not history.enabled():
                self.refresh()
                return
            self.connection_allowed = history.connected()
            if page.entries is None:
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            for child in self.results.get_children():
                child.destroy()
            self.show_error()
            self.show_all()
            return
        self.page = page
        self.render_page()

    def render_page(self) -> None:
        """Filter a delivered snapshot without rescanning files or moving focus."""
        page = self.page
        if page is None or page.entries is None:
            return
        for child in self.results.get_children():
            child.destroy()
        try:
            settings = HintSettings.current()
            shown = 0
            for entry in page.entries:
                action, hidden = queue_state(entry, settings)
                if (
                    self.filter == "pending"
                    and (action not in {"pending", "deferred", "reopened"} or hidden)
                    or self.filter == "hidden"
                    and not hidden
                    or self.filter not in {"pending", "all", "hidden"}
                    and action != self.filter
                ):
                    continue
                shown += 1
                self.results.pack_start(
                    self.entry_widget(entry, action), False, False, 0
                )
            if not shown:
                self.results.pack_start(
                    label(
                        _(
                            "No recorded reviews in this view. An unavailable provider "
                            "or empty local journal is not a zero-result hint search."
                        )
                    ),
                    False,
                    False,
                    0,
                )
            if page.more:
                load = _queue_button(_("Show more recorded reviews"))
                load.connect("clicked", self.cb_more)
                self.results.pack_start(load, False, False, 0)
        except (OSError, ValueError, TypeError, KeyError):
            self.retire_page()
            for child in self.results.get_children():
                child.destroy()
            self.show_error()
        self.show_all()

    def entry_widget(self, entry: dict[str, Any], action: str) -> Gtk.Widget:
        """Show exact identifiers and dated receipts separately from live facts."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("gramps-person-card")
        title = "%s · %s · %s" % (
            entry["provider"],
            entry["identifier"],
            REVIEW_ACTIONS[action],
        )
        box.pack_start(label(title), False, False, 0)
        person = None
        if entry["person"]:
            try:
                person = self.database.get_person_from_handle(entry["person"])
            except HandleError:
                pass
        box.pack_start(
            label(
                _("Local person: %s") % person.get_primary_name().get_regular_name()
                if person
                else _("Local person is not linked or is no longer available.")
            ),
            False,
            False,
            0,
        )
        if entry["versions"]:
            value = entry["versions"][-1]
            box.pack_start(
                label(
                    _("Last recorded assessment: %(state)s · %(time)s")
                    % {
                        "state": LABELS[value["outcome"]],
                        "time": value.get("recorded_at", ""),
                    }
                ),
                False,
                False,
                0,
            )
        actions = _queue_actions()
        review = _queue_button(_("Reopen native review"))
        review.set_sensitive(
            entry["provider"] == "FamilySearch" and self.connection_allowed
        )
        review.connect("clicked", self.cb_review, entry)
        actions.add(review)
        for state in ("deferred", "rejected", "reopened"):
            button = _queue_button(REVIEW_ACTIONS[state])
            button.connect("clicked", self.cb_action, entry, state)
            actions.add(button)
        box.pack_start(actions, False, False, 0)
        if entry["dismissed"] or self.person:
            restore = _queue_button(
                (
                    _("Restore screening dismissal")
                    if entry["dismissed"]
                    else _("Dismiss lead")
                )
            )
            restore.connect("clicked", self.cb_restore, entry, not entry["dismissed"])
            box.pack_start(restore, False, False, 0)
        details = Gtk.Expander(label=_("Local receipts and review history"))
        content = [
            _(
                "Receipts describe past operations. Later edits or Undo may have changed the tree. Remote records were not changed by these local operations."
            )
        ]
        for receipt in entry["actions"]:
            content.append(
                "%s · %s" % (receipt["recorded_at"], REVIEW_ACTIONS[receipt["action"]])
            )
            for item in receipt["items"]:
                content.append(
                    " · ".join("%s: %s" % (key, value) for key, value in item.items())
                )
        details.add(label("\n".join(content)))
        box.pack_start(details, False, False, 0)
        return box

    def cb_enable(self, button: Gtk.CheckButton) -> None:
        """Change only this tree/account's queue preference."""
        if self.current():
            try:
                review_history(self.database, self.session).set_enabled(
                    button.get_active()
                )
            except (OSError, ValueError):
                LOG.warning("Review queue preference could not be saved", exc_info=True)
                self.feedback = _(
                    "The queue preference could not be saved. Its previous setting was retained."
                )
        self.refresh()
        if self.on_change and not self.closed:
            self.on_change()

    def cb_filter(self, choice: Gtk.ComboBoxText) -> None:
        """Filter existing history without modifying evidence or provider status."""
        if not self.current() or not choice.is_ancestor(self):
            return
        self.filter = choice.get_active_id() or "all"
        self.render_page()

    def cb_refresh(self, button: Gtk.Button) -> None:
        """Refresh the rendered scope without reconnecting or fetching."""
        self.refresh()
        if self.on_change and not self.closed:
            self.on_change()

    def cb_more(self, button: Gtk.Button) -> None:
        """Expand the bounded journal page by an explicit user action."""
        self.limit += 30
        self.refresh()

    def cb_action(self, button: Gtk.Button, entry: dict[str, Any], action: str) -> None:
        """Record local identity feedback separately from screening dismissal."""
        if self.current() and button.is_ancestor(self):
            try:
                review_history(self.database, self.session).record_action(
                    entry["provider"], entry["identifier"], entry["person"], action
                )
            except (OSError, ValueError):
                LOG.warning("Review feedback could not be saved", exc_info=True)
                self.feedback = _(
                    "Review feedback could not be saved. Try again after checking local storage."
                )
        self.refresh()
        if self.on_change and not self.closed:
            self.on_change()

    def cb_restore(
        self, button: Gtk.Button, entry: dict[str, Any], dismissed: bool = False
    ) -> None:
        """Hide or restore a local lead without changing the tree or a provider."""
        if self.current() and button.is_ancestor(self):
            try:
                review_history(self.database, self.session).dismiss(
                    entry["key"], dismissed
                )
            except (OSError, ValueError):
                LOG.warning("Review feedback could not be saved", exc_info=True)
                self.feedback = _(
                    "The dismissal could not be updated. Try again after checking local storage."
                )
        self.refresh()
        if self.on_change and not self.closed:
            self.on_change()

    def cb_review(self, button: Gtk.Button, entry: dict[str, Any]) -> None:
        """Re-resolve local/provider identity before entering existing review."""
        from gramps.gui.integrationstatus import (
            linked_familysearch_id,
            open_familysearch_comparison,
        )

        if not self.current() or not button.is_ancestor(self):
            self.refresh()
            return
        identifier = entry["identifier"]
        linked = linked_familysearch_id(self.dbstate, entry["person"])
        if linked and (identifier == linked or identifier.startswith("source:")):
            open_familysearch_comparison(
                self.dbstate,
                self.uistate,
                entry["person"],
                expected_database=self.database,
                expected_fsid=linked,
            )
        elif not identifier.startswith("source:"):
            from gramps.gui.fs.actions import review_incoming_identity

            review_incoming_identity(
                self.dbstate,
                self.uistate,
                self.session,
                identifier,
                self.uistate.window,
            )
        else:
            self.pack_start(
                label(
                    _(
                        "This source's local profile link changed. Select its owner "
                        "and reopen source review through Connections."
                    )
                ),
                False,
                False,
                0,
            )
            self.show_all()


def label(text: str) -> Gtk.Label:
    """Keep explanations readable and selectable at narrow window widths."""
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_line_wrap(True)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    widget.set_max_width_chars(80)
    widget.set_selectable(True)
    return widget


def screening_settings() -> Gtk.Widget:
    """Expose shared assessment and display controls in Integration settings."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    body.set_name("hint-screening-settings")
    heading = label(_("Hint screening"))
    heading.get_style_context().add_class("gramps-person-section")
    body.pack_start(heading, False, False, 0)
    body.pack_start(
        label(
            _(
                "Assess incoming leads before review. These settings never accept, delete or change family records."
            )
        ),
        False,
        False,
        0,
    )
    mode = Gtk.ComboBoxText()
    mode.set_name("hint-screening-mode")
    mode_caption = label(_("Screening mode"))
    mode_caption.set_mnemonic_widget(mode)
    mode.get_accessible().set_name(mode_caption.get_text())
    body.pack_start(mode_caption, False, False, 0)
    for key, title in (
        ("off", _("Off — show unscreened hints")),
        ("basic", _("Basic — names, dates and places")),
        ("standard", _("Standard — include relatives and source context")),
        ("strong_first", _("Strong matches first — keep weaker leads available")),
    ):
        mode.append(key, title)
    mode.set_active_id(HintSettings.current().mode)

    def cb_mode(control: Gtk.ComboBoxText) -> None:
        """Persist the chosen assessment depth through normal preferences."""
        config.set("hints.mode", control.get_active_id() or "off")

    mode.connect("changed", cb_mode)
    body.pack_start(mode, False, False, 0)
    for key, title in (
        ("dates", _("Compare event dates")),
        ("places", _("Compare recorded places")),
        ("relatives", _("Compare relatives in Standard modes")),
        ("occupations", _("Compare occupations in Standard modes")),
        ("show_uncertain", _("Show uncertain and unassessed hints")),
        ("hide_unrelated", _("Hide likely unrelated hints from the default list")),
    ):
        check = Gtk.CheckButton(label=title)
        check.set_name("hint-screening-" + key)
        check.set_active(config.get("hints." + key))

        def cb_setting(control: Gtk.CheckButton, setting: str) -> None:
            """Display choices cannot rewrite the underlying assessment."""
            config.set("hints." + setting, control.get_active())

        check.connect("toggled", cb_setting, key)
        body.pack_start(check, False, False, 0)
    dates = Gtk.Box(spacing=10)
    tolerance = Gtk.SpinButton.new_with_range(0, 20, 1)
    tolerance.set_name("hint-screening-date-tolerance")
    tolerance.set_value(HintSettings.current().date_tolerance)

    def cb_tolerance(control: Gtk.SpinButton) -> None:
        """Set comparison tolerance without rewriting a recorded date."""
        config.set("hints.date_tolerance", control.get_value_as_int())

    tolerance.connect("value-changed", cb_tolerance)
    caption = label(_("Year difference allowed when comparing dates"))
    caption.set_mnemonic_widget(tolerance)
    tolerance.get_accessible().set_name(caption.get_text())
    dates.pack_start(caption, True, True, 0)
    dates.pack_end(tolerance, False, False, 0)
    body.pack_start(dates, False, False, 0)
    body.pack_start(
        label(
            _(
                "Missing information stays unknown. Hidden hints remain accessible, and dismissal can be undone. Privacy protections apply in every mode."
            )
        ),
        False,
        False,
        0,
    )
    body.pack_start(
        label(
            _(
                "Coverage: native FamilySearch profile comparison, incoming sync and source review. Other integration add-ons must use the shared screening interface; website-only hints cannot be screened here."
            )
        ),
        False,
        False,
        0,
    )
    return body


# -------------------------------------------------------------------------
# HintReview
# -------------------------------------------------------------------------
class HintReview(Gtk.Expander):
    """Explain one explicitly opened hint without adding an acceptance stage."""

    def __init__(
        self,
        local: HintRecord | None,
        incoming: HintRecord,
        history: HintHistory | None = None,
    ) -> None:
        """Assess retrieved data locally and retain reversible review feedback."""
        super().__init__()
        self.set_name("hint-screening-review")
        self.local, self.incoming, self.history = local, incoming, history
        self.generation = lifecycle.generation
        self.lifetime_idle = 0
        self.closed = False
        self.lifetime_observer = lifecycle.observe(self.cb_lifetime_changed)
        self.key = (
            history.key(
                incoming.provider,
                incoming.identifier,
                local.identifier if local else "",
            )
            if history
            else ""
        )
        self.subscriptions = [
            config.connect("hints." + key, self.cb_changed)
            for key in (field.name for field in fields(HintSettings))
        ]
        self.connect("destroy", self.cb_destroy)
        self.refresh()

    def cb_changed(self, *args: Any) -> None:
        """Apply changed settings without fetching or resetting checked imports."""
        if not self.closed:
            self.refresh()

    def cb_lifetime_changed(self) -> None:
        """Retire captured provider assertions on the GTK thread."""
        if not self.closed and not self.lifetime_idle:
            self.lifetime_idle = GLib.idle_add(self.cb_retire_lifetime)

    def cb_retire_lifetime(self) -> bool:
        """Remove stale assertions after account, cache or tree invalidation."""
        self.lifetime_idle = 0
        if not self.closed:
            self.refresh()
        return False

    def refresh(self) -> None:
        """Display reasons, source limits and prior assessments without tree writes."""
        child = self.get_child()
        if child:
            child.destroy()
        if self.closed or self.generation != lifecycle.generation:
            self.set_label(_("Review expired — reopen native comparison"))
            self.local = None
            self.incoming = HintRecord("FamilySearch", "")
            self.history = None
            return
        settings = HintSettings.current()
        self.assessment = screen_hints(
            self.local, [self.incoming], settings, self.history, include_hidden=True
        )[0]
        entry: dict[str, Any] = {"versions": [], "dismissed": False}
        failure = self.assessment.get("screening_error") or self.assessment.get(
            "history_error", ""
        )
        if self.history and not failure:
            try:
                entry = self.history.get(self.key)
            except (OSError, ValueError, TypeError, KeyError):
                LOG.warning("Hint screening history could not be saved", exc_info=True)
                failure = _(
                    "Review history could not be saved. The assessment remains available for this session."
                )
        shown = visible_hint(self.assessment, settings, dismissed=entry["dismissed"])
        title = LABELS[self.assessment["outcome"]]
        self.set_label(
            _("Hint screening · review needs attention")
            if failure
            else (
                _("Hint screening · %s") % title
                if shown
                else _("Hidden hint · expand to inspect or restore")
            )
        )
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        body.pack_start(label(title), False, False, 0)
        for key, caption in (
            ("matches", _("Matching facts")),
            ("conflicts", _("Conflicting facts")),
            ("unknown", _("Unknown")),
            ("limitations", _("Limits")),
        ):
            values = self.assessment[key]
            if values:
                body.pack_start(
                    label(caption + ":\n" + "\n".join(values)), False, False, 0
                )
        for source in self.assessment["sources"]:
            inspection = {
                "NOT_ACCESSED": _("Original not inspected"),
                "PROFILE_REFERENCE_ONLY": _(
                    "Source reference retrieved; original not inspected"
                ),
            }.get(source["inspection"], source["inspection"])
            form = (
                _("Tree profile source reference")
                if source["form"] == "Tree profile source reference"
                else source["form"]
            )
            values = [_("Source: %s") % source["locator"], inspection, form]
            for key, caption in (
                ("creator", _("Creator")),
                ("informant", _("Informant")),
                ("recorded_at", _("Recorded")),
                ("lineage", _("Information stream")),
            ):
                if source.get(key):
                    values.append(caption + ": " + source[key])
            body.pack_start(
                label("\n".join(value for value in values if value)),
                False,
                False,
                0,
            )
        if self.assessment["claim_assessments"]:
            details = Gtk.Expander(label=_("Individual assertions and evidence"))
            assertions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            for item in self.assessment["claim_assessments"]:
                state = {
                    "agrees": _("Agrees"),
                    "conflicts": _("Conflicts"),
                    "unknown": _("Unknown"),
                    "year-compatible; exact date unresolved": _(
                        "Years compatible; exact date unresolved"
                    ),
                }.get(item["state"], _("Needs review"))
                text = _("%(claim)s: %(value)s — %(state)s") % {
                    "claim": CLAIM_LABELS.get(item["claim"], item["claim"]),
                    "value": item["value"],
                    "state": state,
                }
                if item["identifier"]:
                    text += "\n" + _("Assertion: %s") % item["identifier"]
                for candidate in item["local"]:
                    text += "\n" + _("In my tree: %s") % candidate["value"]
                if item["evidence_ids"]:
                    text += "\n" + _("Source references: %s") % ", ".join(
                        item["evidence_ids"]
                    )
                assertions.pack_start(label(text), False, False, 0)
            details.add(assertions)
            body.pack_start(details, False, False, 0)
        body.pack_start(label(self.assessment["connection"]), False, False, 0)
        body.pack_start(
            label(_("Next useful evidence: %s") % self.assessment["next_fact"]),
            False,
            False,
            0,
        )
        if failure:
            body.pack_start(label(failure), False, False, 0)
        if self.history and not failure:
            feedback = Gtk.Box(spacing=8)
            for state in ("rejected", "deferred", "reopened"):
                button = Gtk.Button(label=REVIEW_ACTIONS[state])
                button.connect("clicked", self.cb_identity_feedback, state)
                feedback.pack_start(button, False, False, 0)
            body.pack_start(feedback, False, False, 0)
            try:
                actions = self.history.actions(self.key)
                if actions:
                    body.pack_start(
                        label(REVIEW_ACTIONS[actions[-1]["action"]]), False, False, 0
                    )
            except (OSError, ValueError):
                body.pack_start(
                    label(_("Local identity feedback could not be read.")),
                    False,
                    False,
                    0,
                )
            dismiss = Gtk.Button(
                label=(
                    _("Restore dismissed hint")
                    if entry["dismissed"]
                    else _("Dismiss hint")
                )
            )
            dismiss.connect("clicked", self.cb_dismiss, not entry["dismissed"])
            body.pack_start(dismiss, False, False, 0)
        if len(entry["versions"]) > 1:
            versions = Gtk.Expander(
                label=_("Earlier assessments — retained for review")
            )
            previous = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for item in entry["versions"]:
                if item["version"] != self.assessment["version"]:
                    basis = item.get("basis", {})
                    recorded = item.get("recorded_at", "")
                    explanation = LABELS[item["outcome"]] + (
                        " · " + recorded if recorded else ""
                    )
                    explanation += "\n" + "\n".join(item["matches"] + item["conflicts"])
                    for key, caption in (
                        ("local", _("In my tree")),
                        ("incoming", _("Incoming record")),
                    ):
                        record = basis.get(key) or {}
                        for fact in record.get("facts", []):
                            explanation += "\n" + _(
                                "%(side)s · %(claim)s: %(value)s"
                            ) % {
                                "side": caption,
                                "claim": CLAIM_LABELS.get(fact["claim"], fact["claim"]),
                                "value": fact["value"],
                            }
                    previous.pack_start(
                        label(explanation),
                        False,
                        False,
                        0,
                    )
            versions.add(previous)
            body.pack_start(versions, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(150)
        scroll.set_max_content_height(250)
        scroll.set_propagate_natural_height(True)
        scroll.add(body)
        self.add(scroll)
        scroll.show_all()

    def cb_dismiss(self, button: Gtk.Button, dismissed: bool) -> None:
        """Change feedback only and expose a storage failure without a false success."""
        if self.generation != lifecycle.generation:
            self.refresh()
            return
        if self.history:
            try:
                self.history.dismiss(self.key, dismissed)
            except (OSError, ValueError):
                button.set_label(_("Could not save dismissal; try again"))
                return
            self.refresh()

    def cb_identity_feedback(self, button: Gtk.Button, action: str) -> None:
        """Keep local identity decisions separate from provider hint dismissal."""
        if self.generation != lifecycle.generation:
            self.refresh()
            return
        if self.history:
            try:
                self.history.record_action(
                    self.incoming.provider,
                    self.incoming.identifier,
                    self.local.identifier if self.local else "",
                    action,
                )
            except (OSError, ValueError):
                button.set_label(_("Could not save feedback; try again"))
                return
            self.refresh()

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Detach settings listeners with their owning comparison."""
        for subscription in self.subscriptions:
            config.disconnect(subscription)
        self.closed = True
        lifecycle.unobserve(self.lifetime_observer)
        if self.lifetime_idle:
            GLib.source_remove(self.lifetime_idle)
            self.lifetime_idle = 0
        self.local = self.history = None
