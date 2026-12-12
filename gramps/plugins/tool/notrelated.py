#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009   Stephane Charette
# Copyright (C) 2008        Brian Matherly
# Copyright (C) 2010        Jakim Friant
# Copyright (C) 2010        Nick Hall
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"Find people who are not related to the selected person"

# ------------------------------------------------------------------------
#
# Standard Python modules
#
# ------------------------------------------------------------------------
import logging
from time import monotonic
from collections.abc import Generator
from typing import Any

# ------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# ------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject, GLib

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
ngettext = glocale.translation.ngettext  # else "nearby" comments are ignored
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gen.errors import WindowActiveError, HandleError
from gramps.gui.plug import tool
from gramps.gui.relatedpeople import RelatedPeopleScan
from gramps.gui.editors import EditPerson, EditFamily
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.utils import ProgressMeter
from gramps.gui.display import display_help
from gramps.gui.glade import Glade
from gramps.gen.lib import Tag, Person
from gramps.gen.types import PersonHandle, FamilyHandle
from gramps.gen.db import DbTxn

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Not_Related", "manual")


# ------------------------------------------------------------------------
#
# NotRelated class
#
# ------------------------------------------------------------------------
class NotRelated(tool.ActivePersonTool, ManagedWindow):
    def __init__(self, dbstate, user, options_class, name, callback=None):
        uistate = user.uistate
        tool.ActivePersonTool.__init__(self, dbstate, uistate, options_class, name)

        if self.fail:  # bug #2709 -- fail if we have no active person
            return

        person_handle = uistate.get_active("Person")
        person = dbstate.db.get_person_from_handle(person_handle)
        self.name = person.get_primary_name().get_regular_name()
        self.title = _('Not related to "%s"') % self.name
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.dbstate = dbstate
        self.uistate = uistate
        self.db = dbstate.db
        self.root_handle = person_handle
        self._closed = False
        self._retired = False
        self._generation = 0
        self._source = 0
        self._in_batch = False
        self._reading = False
        self._pending_iterators: list[Generator[tuple[str, Any], None, None]] = []
        self._run: dict[str, Any] | None = None
        self._revision = 0
        self._results_revision: int | None = None
        self._db_handlers: list[int] = []
        self._state_handlers: list[int] = []
        self._tagging = False
        self._expected_tag_signals: dict[str, set[str]] = {}
        self._tag_external_change = False
        self.progress: ProgressMeter | None = None

        topDialog = Glade()

        topDialog.connect_signals(
            {
                "destroy_passed_object": self.close,
                "on_help_clicked": self.on_help_clicked,
                "on_delete_event": self.close,
            }
        )

        window = topDialog.toplevel
        title = topDialog.get_object("title")
        self.title_label = title
        self.set_window(window, title, self.title)
        self.setup_configs("interface.notrelated", 450, 400)

        self.tagcombo = topDialog.get_object("tagcombo")
        tagmodel = Gtk.ListStore(str)
        self.tagcombo.set_model(tagmodel)
        self.tagcombo.set_entry_text_column(0)
        tagmodel.append((_("ToDo"),))
        tagmodel.append((_("NotRelated"),))
        self.tagcombo.set_sensitive(False)

        self.tagapply = topDialog.get_object("tagapply")
        self.tagapply.set_sensitive(False)
        self.tagapply.connect("clicked", self.applyTagClicked)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_margin_start(8)
        self.status.set_margin_end(8)
        self.window.get_content_area().pack_start(self.status, False, False, 6)
        actions = Gtk.Box(spacing=8)
        self.find_button = Gtk.Button(label=_("Find again"))
        self.find_button.connect("clicked", self.cb_find)
        actions.pack_start(self.find_button, False, False, 0)
        self.person_button = Gtk.Button(label=_("Open person"))
        self.person_button.connect("clicked", self.cb_open_person)
        actions.pack_start(self.person_button, False, False, 0)
        self.family_button = Gtk.Button(label=_("Open parent family"))
        self.family_button.connect("clicked", self.cb_open_family)
        actions.pack_start(self.family_button, False, False, 0)
        self.window.get_content_area().pack_start(actions, False, False, 6)

        # setup the columns
        self.model = Gtk.TreeStore(
            GObject.TYPE_STRING,  # 0==name
            GObject.TYPE_STRING,  # 1==person gid
            GObject.TYPE_STRING,  # 2==parents
            GObject.TYPE_STRING,  # 3==tags
            GObject.TYPE_STRING,
            GObject.TYPE_STRING,  # 5==exact person handle
            GObject.TYPE_STRING,  # 6==exact main parent family handle
        )  # 4==family gid (not shown to user)

        # note -- don't assign the model to the tree until it has been populated,
        # otherwise the screen updates are terribly slow while names are appended
        self.treeView = topDialog.get_object("treeview")
        col1 = Gtk.TreeViewColumn(_("Name"), Gtk.CellRendererText(), text=0)
        col2 = Gtk.TreeViewColumn(_("ID"), Gtk.CellRendererText(), text=1)
        col3 = Gtk.TreeViewColumn(_("Parents"), Gtk.CellRendererText(), text=2)
        col4 = Gtk.TreeViewColumn(_("Tags"), Gtk.CellRendererText(), text=3)
        col1.set_resizable(True)
        col2.set_resizable(True)
        col3.set_resizable(True)
        col4.set_resizable(True)
        col1.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col2.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col3.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col4.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        col1.set_sort_column_id(0)
        #        col2.set_sort_column_id(1)
        #        col3.set_sort_column_id(2)
        col4.set_sort_column_id(3)
        self.treeView.append_column(col1)
        self.treeView.append_column(col2)
        self.treeView.append_column(col3)
        self.treeView.append_column(col4)
        self.treeSelection = self.treeView.get_selection()
        self.treeSelection.set_mode(Gtk.SelectionMode.MULTIPLE)
        self.treeSelection.set_select_function(self.selectIsAllowed, None)
        self.treeSelection.connect("changed", self.rowSelectionChanged)
        self.treeView.connect("row-activated", self.rowActivated)
        self.treeView.set_model(self.model)

        # initialize a few variables we're going to need
        self.numberOfPeopleInDatabase = self.db.get_number_of_people()
        self.numberOfRelatedPeople = 0
        self.numberOfUnrelatedPeople = 0

        self.connect_search_signals()
        self.show()
        self.rowSelectionChanged(self.treeSelection)
        self.cb_find(self.find_button)

    def iterIsSeparator(self, model, iter):
        # return True only if the row is to be treated as a separator
        if self.model.get_value(iter, 1) == "":  # does the row have a GID?
            return True
        return False

    def selectIsAllowed(self, selection, model, path, isSelected, userData):
        # return True/False depending on if the row being selected is a leaf node
        iterator = model.get_iter(path)
        return bool(model.get_value(iterator, 5))

    def rowSelectionChanged(self, selection):
        """Keep browsing separate from fresh, writable-tree tagging."""
        model, paths = selection.get_selected_rows()
        selected = [model[path] for path in paths if model[path][5]]
        same_tree = self.same_tree()
        actionable = (
            same_tree
            and self._run is None
            and not self._tagging
            and self._results_revision is not None
            and self._results_revision == self._revision
            and not self.db.readonly
        )
        self.tagcombo.set_sensitive(bool(selected) and actionable)
        self.tagapply.set_sensitive(bool(selected) and actionable)
        self.person_button.set_sensitive(
            same_tree and len(selected) == 1 and not self._tagging
        )
        self.family_button.set_sensitive(
            same_tree
            and len(selected) == 1
            and bool(selected[0][6])
            and not self._tagging
        )

    def rowActivated(self, treeView, path, column):
        """Retain native parent-family-first activation with exact saved handles."""
        row = self.model[path]
        if row[5]:
            self.open_record(row[6] or row[5], bool(row[6]))

    def same_tree(self) -> bool:
        """Require the exact original open database lifetime."""
        return (
            not self._closed
            and self.dbstate.is_open()
            and not self._retired
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def open_record(self, handle: PersonHandle | FamilyHandle, family: bool) -> None:
        """Open one explicit original native record without resolving a displayed ID."""
        if not self.same_tree() or self._tagging:
            return
        try:
            record = (
                self.db.get_family_from_handle(handle)
                if family
                else self.db.get_person_from_handle(handle)
            )
            if record is None:
                self.status.set_text(
                    _("This record is no longer available. Run Find again.")
                )
                return
            editor = EditFamily if family else EditPerson
            editor(self.dbstate, self.uistate, [], record)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the exact Not Related record")
            self.status.set_text(_("The selected record could not be opened."))

    def selected_row(self) -> Gtk.TreeModelRow | None:
        """Return one exact selected leaf without inferring a group action."""
        model, paths = self.treeSelection.get_selected_rows()
        return model[paths[0]] if len(paths) == 1 and model[paths[0]][5] else None

    def cb_open_person(self, button: Gtk.Button) -> None:
        """Open the deliberately selected Person rather than its parent Family."""
        row = self.selected_row()
        if row is not None:
            self.open_record(row[5], False)

    def cb_open_family(self, button: Gtk.Button) -> None:
        """Open the exact parent Family captured in the completed display row."""
        row = self.selected_row()
        if row is not None and row[6]:
            self.open_record(row[6], True)

    def on_help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""
        display_help(WIKI_HELP_PAGE, WIKI_HELP_SEC)

    def cb_find(self, button: Gtk.Button) -> None:
        """Start a same-anchor replacement discovery without clearing complete results."""
        if self._run is not None or self._tagging or not self.same_tree():
            return
        if self.uistate.busy:
            self.status.set_text(_("Wait for the current operation before searching."))
            return
        self._generation += 1
        try:
            anchor = self.db.get_person_from_handle(self.root_handle)
            if anchor is None:
                self.status.set_text(
                    _("The original selected Person is no longer available.")
                )
                return
            scanner = RelatedPeopleScan(self.db, self.root_handle)
            model, paths = self.treeSelection.get_selected_rows()
            selected = {model[path][5] for path in paths if model[path][5]}
            run = {
                "generation": self._generation,
                "revision": self._revision,
                "scan": scanner,
                "iterator": scanner.scan(),
                "model": Gtk.TreeStore(str, str, str, str, str, str, str),
                "groups": {},
                "selection": selected,
                "references": [],
                "name": anchor.get_primary_name().get_regular_name(),
                "cancelled": False,
            }
            self._run = run
            self.find_button.set_sensitive(False)
            self.rowSelectionChanged(self.treeSelection)
            self.status.set_text(
                _(
                    "Reading native family links. Previous complete results remain available."
                )
            )
            progress = ProgressMeter(
                self.title,
                _("Finding related people"),
                parent=self.window,
                can_cancel=True,
                cancel_callback=self.cb_cancel,
            )
            if self._run is not run or not self.same_tree():
                progress.close()
                return
            self.progress = progress
            self._source = GLib.idle_add(self.cb_scan_batch, run["generation"])
        except Exception:
            LOG.warning("Could not start native Not Related discovery")
            self.finish_search(_("The relationship search could not start."))

    def cb_cancel(self, *args: Any) -> bool:
        """Cancel only discovery, between native reads, without changing records."""
        if self._run is not None:
            self._run["cancelled"] = True
        if self.progress is not None:
            self.progress.handle_cancel(*args)
        return True

    def search_problem(self, run: dict[str, Any]) -> str:
        """Require one unchanged original database snapshot for complete publication."""
        if not self.same_tree() or run["generation"] != self._generation:
            return _("The original family tree is no longer available.")
        if run["revision"] != self._revision:
            return _(
                "Saved records changed. Run Find again to read current relationships."
            )
        return ""

    def cb_scan_batch(self, generation: int) -> bool:
        """Stage a short slice of complete-result discovery on GTK's native thread."""
        run = self._run
        if run is None or generation != run["generation"] or self._closed:
            return False
        if self._in_batch:
            return True
        self._in_batch = True
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                problem = self.search_problem(run)
                if problem or run["cancelled"]:
                    self.finish_search(problem, cancelled=run["cancelled"])
                    return False
                try:
                    self._reading = True
                    try:
                        kind, payload = next(run["iterator"])
                    finally:
                        self._reading = False
                        self.release_pending_iterators()
                except StopIteration:
                    self.finish_search()
                    return False
                if self._run is not run or self._closed or self.progress is None:
                    return False
                if kind == "phase":
                    headers = {
                        "connected": _("Finding related people"),
                        "complement": _("Finding people outside the related set"),
                        "rows": _("Reading names, parents and tags"),
                    }
                    self.progress.set_pass(
                        headers[payload], 100, ProgressMeter.MODE_ACTIVITY
                    )
                elif kind == "row":
                    surname, name, gid, parents, tags, family_gid, handle, family = (
                        payload
                    )
                    group = run["groups"].get(surname)
                    if group is None:
                        group = run["model"].append(
                            None, [surname, "", "", "", "", "", ""]
                        )
                        run["groups"][surname] = group
                    node = run["model"].append(
                        group, [name, gid, parents, tags, family_gid, handle, family]
                    )
                    if handle in run["selection"]:
                        run["references"].append(
                            Gtk.TreeRowReference.new(
                                run["model"], run["model"].get_path(node)
                            )
                        )
                if self._run is not run or self._closed or self.progress is None:
                    return False
                self.progress.step()
                # Native progress dispatches GTK events. Recheck all lifetimes
                # before the next read or before publishing a completed model.
                if self._run is not run:
                    return False
                if monotonic() >= deadline:
                    break
            return True
        except Exception:
            LOG.warning("Native Not Related discovery could not finish")
            self.finish_search(_("A native relationship read failed."))
            return False
        finally:
            self._in_batch = False

    def finish_search(self, problem: str = "", cancelled: bool = False) -> None:
        """Publish only a complete unchanged scan; retain the preceding review otherwise."""
        run = self._run
        self._run = None
        source, self._source = self._source, 0
        if source:
            GLib.source_remove(source)
        progress, self.progress = self.progress, None
        if progress is not None:
            progress.close()
        if run is not None:
            if self._reading:
                self._pending_iterators.append(run["iterator"])
            else:
                try:
                    run["iterator"].close()
                except Exception:
                    LOG.warning("Could not release the native relationship reader")
        if self._closed:
            return
        if self._retired:
            self.status.set_text(
                _(
                    "The original family tree closed or changed. Reopen this tool in the intended tree."
                )
            )
            self.find_button.set_sensitive(False)
            self.rowSelectionChanged(self.treeSelection)
            return
        self.find_button.set_sensitive(self.same_tree() and not self._tagging)
        if run is None:
            if problem:
                self.status.set_text(problem)
            self.rowSelectionChanged(self.treeSelection)
            return
        problem = problem or self.search_problem(run)
        if problem or cancelled:
            self.status.set_text(
                _(
                    "Search cancelled. Previous complete results and selection are retained."
                )
                if cancelled
                else _("Search stopped. Previous complete results are retained. %s")
                % problem
            )
            self.rowSelectionChanged(self.treeSelection)
            return
        sort_column, sort_order = self.model.get_sort_column_id()
        if sort_column is None or sort_column < 0:
            sort_column, sort_order = 0, Gtk.SortType.ASCENDING
        self.model = run["model"]
        self.model.set_sort_column_id(sort_column, sort_order)
        self._results_revision = run["revision"]
        self.name = run["name"]
        self.title = _('Not related to "%s"') % self.name
        self.window.set_title(self.title)
        scanner = run["scan"]
        self.numberOfPeopleInDatabase = scanner.total
        self.numberOfRelatedPeople = len(scanner.connected)
        self.numberOfUnrelatedPeople = len(scanner.unrelated)
        self.treeView.set_model(self.model)
        self.treeView.expand_all()
        for reference in run["references"]:
            path = reference.get_path()
            if path is not None:
                self.treeSelection.select_path(path)
        self.title_label.set_text(
            _("Everyone in the database is related to %s") % self.name
            if not scanner.unrelated
            else self.title
        )
        self.status.set_text(
            _(
                "Complete search: %(total)d people; %(related)d related; %(unrelated)d not related."
            )
            % {
                "total": scanner.total,
                "related": len(scanner.connected),
                "unrelated": len(scanner.unrelated),
            }
        )
        self.rowSelectionChanged(self.treeSelection)

    def release_pending_iterators(self) -> None:
        """Release readers retired by a callback only after their current read unwinds."""
        pending, self._pending_iterators = self._pending_iterators, []
        for iterator in pending:
            try:
                iterator.close()
            except Exception:
                LOG.warning("Could not release a retired native relationship reader")

    def connect_search_signals(self) -> None:
        """Observe saved family-graph/name/tag changes without disabling native signals."""
        for signal in ("database-changed", "no-database"):
            handler = self.dbstate.connect(signal, self.cb_tree_changed)
            if handler is not None:
                self._state_handlers.append(handler)
        for category in ("person", "family", "tag"):
            for action in ("add", "update", "delete", "rebuild"):
                signal = "%s-%s" % (category, action)
                handler = self.db.connect(
                    signal,
                    lambda *args, kind=signal: self.cb_saved_records(kind, *args),
                )
                if handler is not None:
                    self._db_handlers.append(handler)

    def cb_saved_records(self, signal: str, *args: Any) -> None:
        """Retire relation-dependent tag actions when saved source records change."""
        self._revision += 1
        expected = self._expected_tag_signals.get(signal, set())
        handles = (
            set(args[0]) if args and isinstance(args[0], (list, tuple, set)) else set()
        )
        if self._tagging and handles and handles <= expected:
            return
        if self._tagging:
            self._tag_external_change = True
        self._results_revision = None
        if not self._closed:
            self.status.set_text(
                _(
                    "Saved records changed. Existing results remain inspectable; run Find again before tagging."
                )
            )
            self.rowSelectionChanged(self.treeSelection)

    def cb_tree_changed(self, *args: Any) -> None:
        """Retire the original tree lifetime and erase its private result identities."""
        self._retired = True
        self._results_revision = None
        if self._run is not None:
            self._run["cancelled"] = True
            if not self._in_batch:
                self.finish_search(_("The original family tree closed or changed."))
        self.model.clear()
        self.name = ""
        self.root_handle = ""
        self.title = _("Not Related")
        self.window.set_title(self.title)
        self.title_label.set_text(_("The original family tree closed or changed."))
        self.status.set_text(_("Reopen this tool in the intended family tree."))
        self.find_button.set_sensitive(False)
        self.rowSelectionChanged(self.treeSelection)

    def clean_up(self) -> None:
        """Release idle scans, backend iterators and every original-tree observer."""
        self._closed = True
        self.finish_search(cancelled=True)
        for handler in self._db_handlers:
            self.db.disconnect(handler)
        for handler in self._state_handlers:
            self.dbstate.disconnect(handler)
        self._db_handlers.clear()
        self._state_handlers.clear()
        self.model.clear()
        self.name = ""
        ManagedWindow.clean_up(self)

    def applyTagClicked(self, button):
        """Tag exact fresh selected people in one non-cancellable native Undo transaction."""
        if (
            not self.same_tree()
            or self.db.readonly
            or self._tagging
            or self._run is not None
            or self._results_revision is None
            or self._results_revision != self._revision
        ):
            self.status.set_text(
                _("Run Find again in the original writable tree before tagging.")
            )
            return
        model, paths = self.treeSelection.get_selected_rows()
        targets = [
            (model[path][5], Gtk.TreeRowReference.new(model, path))
            for path in paths
            if model[path][5]
        ]
        tag_name = self.tagcombo.get_active_text()
        if not targets or not tag_name:
            return
        revision = self._revision
        self._tagging = True
        self._tag_external_change = False
        self._expected_tag_signals = {
            "person-update": {handle for handle, _row in targets}
        }
        self.find_button.set_sensitive(False)
        self.rowSelectionChanged(self.treeSelection)
        progress = None
        committed = False
        try:
            if len(targets) > 1:
                progress = ProgressMeter(
                    self.title, _("Preparing selected tags"), parent=self.window
                )
                progress.set_pass(
                    ngettext(
                        "Setting tag for {number_of} person",
                        "Setting tag for {number_of} people",
                        len(targets),
                    ).format(number_of=len(targets)),
                    len(targets),
                )
            # Progress construction can dispatch events. Collect exact records
            # only after it returns, and never dispatch GTK during the write.
            if (
                not self.same_tree()
                or self.db.readonly
                or self._revision != revision
                or self._results_revision != revision
                or self.model is not model
            ):
                self.status.set_text(
                    _(
                        "Reviewed records changed. Nothing was submitted for tagging; run Find again."
                    )
                )
                return
            people = []
            contexts = {}
            for handle, reference in targets:
                person = self.db.get_person_from_handle(handle)
                if person is None or reference.get_path() is None:
                    raise HandleError(_("A selected Person is no longer available."))
                people.append(person)
                contexts[handle] = self.person_context(person)
            with DbTxn(_("Tag not related"), self.db) as transaction:
                tag = self.db.get_tag_from_name(tag_name)
                if tag is None:
                    tag = Tag()
                    tag.set_name(tag_name)
                    tag.set_priority(self.db.get_number_of_tags())
                    tag_handle = self.db.add_tag(tag, transaction)
                    self._expected_tag_signals["tag-add"] = {tag_handle}
                else:
                    tag_handle = tag.get_handle()
                for person in people:
                    if tag_handle not in person.get_tag_list():
                        person.add_tag(tag_handle)
                        self.db.commit_person(person, transaction)
            committed = True
            # Keep operation ownership through DbTxn.__exit__: native observers
            # run during commit before its transaction and Undo state finalise.
            if not self.same_tree() or self.model is not model:
                return
            for handle, reference in targets:
                person = self.db.get_person_from_handle(handle)
                if person is None or self.person_context(person) != contexts[handle]:
                    self._tag_external_change = True
                path = reference.get_path()
                if person is not None and path is not None:
                    model.set_value(model.get_iter(path), 3, self.get_tag_list(person))
            if self._tag_external_change:
                self._results_revision = None
                self.status.set_text(
                    _(
                        "Tags were saved, but source records also changed. Run Find again before further tagging."
                    )
                )
            else:
                self._results_revision = self._revision
                self.status.set_text(
                    _(
                        "Tags saved for the exact selected people. Native Undo remains available."
                    )
                )
        except Exception:
            LOG.warning("Native Not Related tagging did not finish cleanly")
            self._results_revision = None
            if not self._closed:
                self.status.set_text(
                    _(
                        "Tags were saved, but their result display could not refresh. Run Find again before further tagging."
                    )
                    if committed
                    else _(
                        "Tagging did not finish cleanly. Inspect saved records and run Find again before retrying; some changes may already be saved."
                    )
                )
        finally:
            self._tagging = False
            self._expected_tag_signals.clear()
            if progress is not None:
                progress.close()
            if not self._closed:
                self.find_button.set_sensitive(self.same_tree())
                self.rowSelectionChanged(self.treeSelection)

    def person_context(self, person: Person) -> tuple[object, ...]:
        """Compare name and family context independently of the tag assignment."""
        return (
            person.get_primary_name().serialize(),
            person.get_gramps_id(),
            tuple(person.get_family_handle_list()),
            tuple(person.get_parent_family_handle_list()),
            person.get_main_parents_family_handle(),
        )

    def build_menu_names(self, obj):
        return (self.title, None)

    def get_tag_list(self, person):
        """
        Return a sorted list of tag names for the given person.
        """
        tags = []
        for handle in person.get_tag_list():
            tag = self.db.get_tag_from_handle(handle)
            tags.append(tag.get_name())
        tags.sort(key=glocale.sort_key)
        # TODO for Arabic, should the next line's comma be translated?
        return ", ".join(tags)


# ------------------------------------------------------------------------
#
# NotRelatedOptions
#
# ------------------------------------------------------------------------
class NotRelatedOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        """Initialize the options class"""
        tool.ToolOptions.__init__(self, name, person_id)
