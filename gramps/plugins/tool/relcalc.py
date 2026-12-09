#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Gary Burton
# Copyright (C) 2010       Jakim Friant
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

"""Tools/Utilities/Relationship Calculator"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GNOME libraries
#
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.display.name import displayer as name_displayer
from gramps.gui.managedwindow import ManagedWindow
from gramps.gui.views.treemodels import PersonTreeModel
from gramps.plugins.lib.libpersonview import BasePersonView
from gramps.gen.relationship import get_relationship_calculator
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gui.display import display_help
from gramps.gui.editors import EditPerson
from gramps.gen.errors import WindowActiveError
from gramps.gen.config import config
from gramps.gen.types import PersonHandle
from gramps.gen.lib import Person

from gramps.gui.dialog import ErrorDialog
from gramps.gui.plug import tool
from gramps.gui.glade import Glade

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

LOG = logging.getLogger(__name__)

column_names = [column[0] for column in BasePersonView.COLUMNS]
WIKI_HELP_PAGE = URL_MANUAL_PAGE + "_-_Tools"
WIKI_HELP_SEC = _("Relationship Calculator")


# -------------------------------------------------------------------------
#
# RelCalc
#
# -------------------------------------------------------------------------
class RelCalc(tool.Tool, ManagedWindow):
    """Read native relationships for a captured pair in the original tree."""

    def __init__(self, dbstate, user, options_class, name, callback=None):
        """Keep the native chooser and add a same-tree complete-result desk."""
        uistate = user.uistate
        tool.Tool.__init__(self, dbstate, options_class, name)
        ManagedWindow.__init__(self, uistate, [], self.__class__)
        self.dbstate = dbstate
        self._closed = False
        self._retired = False
        self._revision = 0
        self._generation = 0
        self._source = 0
        self._model_source = 0
        self._handlers: list[tuple[Any, int]] = []
        self._result: dict[str, Any] | None = None
        self.anchor_handle: PersonHandle | None = uistate.get_active("Person")
        self.relationship = get_relationship_calculator()
        self.relationship.connect_db_signals(dbstate)

        for data in BasePersonView.CONFIGSETTINGS:
            if data[0] == "columns.rank":
                colord = data[1]
            elif data[0] == "columns.visible":
                colvis = data[1]
            elif data[0] == "columns.size":
                colsize = data[1]
        self.colord = [
            (int(col in colvis), col, size) for col, size in zip(colord, colsize)
        ]
        self.glade = Glade()
        anchor = (
            self.db.get_person_from_handle(self.anchor_handle)
            if self.anchor_handle
            else None
        )
        anchor_name = name_displayer.display(anchor) if anchor else ""
        self.title = _("Relationship calculator: %(person_name)s") % {
            "person_name": anchor_name
        }
        self.titlelabel = self.glade.get_object("title")
        self.set_window(
            self.glade.toplevel,
            self.titlelabel,
            _("Relationship to %(person_name)s") % {"person_name": anchor_name},
            self.title,
        )
        self.setup_configs("interface.relcalc", 680, 640)
        self.tree = self.glade.get_object("peopleList")
        self.text = self.glade.get_object("text1")
        self.textbuffer = Gtk.TextBuffer()
        self.text.set_buffer(self.textbuffer)
        self.model = PersonTreeModel(self.db, uistate)
        self.tree.set_model(self.model)
        self.selection = self.tree.get_selection()
        self.selection.set_mode(Gtk.SelectionMode.SINGLE)
        self.columns = []
        for visible, number, size in self.colord:
            if not visible:
                continue
            column = Gtk.TreeViewColumn(
                column_names[number], Gtk.CellRendererText(), markup=number
            )
            column.set_resizable(True)
            column.set_min_width(60)
            column.set_sizing(Gtk.TreeViewColumnSizing.GROW_ONLY)
            self.tree.append_column(column)
            self.columns.append(column)
        self.tree.connect("key-press-event", self.cb_key_press)
        self.changedkey = self.selection.connect("changed", self.cb_selection_changed)
        self.closebtn = self.glade.get_object("button5")
        self.closebtn.connect("clicked", self.close)
        self.glade.get_object("help_btn").connect("clicked", self.cb_help)
        self.glade.connect_signals({"on_delete_event": self.close})
        self.build_result_desk()
        self.connect_result_signals()
        if not anchor:
            self.window.hide()
            ErrorDialog(
                _("Active person has not been set"),
                _("You must select an active person for this tool to work properly."),
                parent=uistate.window,
            )
            self.close()
            return
        self.status.set_text(
            _("Select a Person. The opening Person remains the relationship anchor.")
        )
        self.update_actions()
        self.show()

    def build_result_desk(self) -> None:
        """Add literal calculation context, exact ancestor rows and explicit actions."""
        content = self.glade.get_object("vbox1")
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        controls.pack_start(self.status, True, True, 0)
        self.recalculate = Gtk.Button(label=_("Recalculate"))
        self.recalculate.connect("clicked", self.cb_recalculate)
        controls.pack_end(self.recalculate, False, False, 0)
        content.pack_start(controls, False, False, 0)
        content.reorder_child(controls, 2)
        self.context = Gtk.Label(xalign=0)
        self.context.set_line_wrap(True)
        self.context.set_selectable(True)
        content.pack_start(self.context, False, False, 0)
        content.reorder_child(self.context, 3)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.open_anchor = Gtk.Button(label=_("Open anchor Person"))
        self.open_anchor.connect("clicked", self.cb_open_pair, 0)
        self.open_other = Gtk.Button(label=_("Open compared Person"))
        self.open_other.connect("clicked", self.cb_open_pair, 1)
        self.copy_button = Gtk.Button(label=_("Copy result"))
        self.copy_button.connect("clicked", self.cb_copy)
        for button in (self.open_anchor, self.open_other, self.copy_button):
            actions.pack_start(button, False, False, 0)
        content.pack_start(actions, False, False, 0)
        ancestor_heading = Gtk.Label(label=_("Common ancestor occurrences"), xalign=0)
        content.pack_start(ancestor_heading, False, False, 0)
        self.ancestor_model = Gtk.ListStore(str, str, str, str)
        self.ancestors = Gtk.TreeView(model=self.ancestor_model)
        for label, number in (
            (_("Relationship"), 0),
            (_("Person"), 1),
            (_("Record ID"), 2),
        ):
            column = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=number)
            column.set_resizable(True)
            self.ancestors.append_column(column)
        self.ancestors.get_accessible().set_name(_("Exact common ancestor occurrences"))
        self.ancestors.get_selection().connect("changed", self.cb_ancestor_selected)
        self.ancestors.connect("row-activated", self.cb_ancestor_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(100)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.ancestors)
        content.pack_start(scroll, False, True, 0)
        self.ancestor_detail = Gtk.Label(xalign=0)
        self.ancestor_detail.set_line_wrap(True)
        self.ancestor_detail.set_selectable(True)
        content.pack_start(self.ancestor_detail, False, False, 0)
        self.open_ancestor = Gtk.Button(label=_("Open selected ancestor"))
        self.open_ancestor.connect("clicked", self.cb_open_ancestor)
        content.pack_start(self.open_ancestor, False, False, 0)

    def same_tree(self) -> bool:
        """Require the original open database and tool lifetime."""
        return (
            not self._closed
            and not self._retired
            and self.dbstate.is_open()
            and self.dbstate.db is self.db
            and self.db.is_open()
        )

    def selected_handle(self) -> PersonHandle | None:
        """Resolve the exact native Person row, including surname-group selection."""
        model, node = self.selection.get_selected()
        return model.get_handle_from_iter(node) if node is not None else None

    def result_current(self) -> bool:
        """Allow record actions only for the displayed unchanged calculation context."""
        return bool(
            self.same_tree()
            and self._result is not None
            and self._result["revision"] == self._revision
            and self._result["depth"] == config.get("behavior.generation-depth")
        )

    def update_actions(self) -> None:
        """Separate current chooser actions from the retained result's exact targets."""
        current = self.result_current()
        self.recalculate.set_sensitive(
            self.same_tree() and bool(self.selected_handle())
        )
        self.open_anchor.set_sensitive(current)
        self.open_other.set_sensitive(current)
        self.copy_button.set_sensitive(self.same_tree() and self._result is not None)
        _model, node = self.ancestors.get_selection().get_selected()
        self.open_ancestor.set_sensitive(current and node is not None)

    def cancel_pending(self) -> None:
        """Remove a queued selection calculation before the native call starts."""
        self._generation += 1
        source, self._source = self._source, 0
        if source:
            GLib.source_remove(source)

    def cb_selection_changed(self, selection: Gtk.TreeSelection) -> None:
        """Coalesce rapid chooser changes without replacing complete results early."""
        self.queue_calculation(180)

    def cb_recalculate(self, button: Gtk.Button) -> None:
        """Explicitly recalculate the currently selected exact pair."""
        self.queue_calculation(0)

    def queue_calculation(self, delay: int) -> None:
        """Schedule one captured pair on GTK's thread; the native call remains blocking."""
        self.cancel_pending()
        handle = self.selected_handle()
        self.update_actions()
        if not self.same_tree() or not handle:
            return
        self.status.set_text(
            _("Calculation queued. Previous complete results remain below.")
        )
        self._source = GLib.timeout_add(
            delay, self.cb_calculate, self._generation, handle
        )

    def cb_calculate(self, generation: int, handle: PersonHandle) -> bool:
        """Publish the complete native result only for its captured pair and revision."""
        self._source = 0
        if (
            generation != self._generation
            or not self.same_tree()
            or self.selected_handle() != handle
        ):
            return False
        if self.uistate.busy:
            self.status.set_text(
                _("Wait for the current operation, then select Recalculate.")
            )
            return False
        revision = self._revision
        depth = config.get("behavior.generation-depth")
        try:
            anchor = self.db.get_person_from_handle(self.anchor_handle)
            other = self.db.get_person_from_handle(handle)
            if anchor is None or other is None:
                self.status.set_text(
                    _(
                        "One of the selected people is no longer available. Previous results remain inspectable."
                    )
                )
                return False
            self.relationship.set_depth(depth)
            rel_strings, common_an = self.relationship.get_all_relationships(
                self.db, anchor, other
            )
            diagnostics = getattr(
                self.relationship, "get_last_relationship_messages", None
            )
            messages = tuple(diagnostics()) if callable(diagnostics) else ()
            result = self.prepare_result(
                anchor, other, rel_strings, common_an, messages, revision, depth
            )
            if (
                not self.same_tree()
                or generation != self._generation
                or revision != self._revision
                or depth != config.get("behavior.generation-depth")
                or self.selected_handle() != handle
            ):
                return False
            self._result = result
            self.textbuffer.set_text(result["text"])
            self.context.set_text(result["context"])
            self.ancestor_model.clear()
            for row in result["ancestors"]:
                self.ancestor_model.append(row)
            self.ancestor_detail.set_text("")
            self.status.set_text(
                _(
                    "Complete native calculation. Opening people does not change the anchor."
                )
            )
            self.titlelabel.set_text(
                _("Relationship to %(person_name)s")
                % {"person_name": name_displayer.display(anchor)}
            )
        except Exception:
            LOG.warning("Native relationship calculation could not finish")
            self.status.set_text(
                _(
                    "The calculation failed. Previous complete results remain inspectable; select Recalculate to retry."
                )
            )
        finally:
            self.update_actions()
        return False

    def prepare_result(
        self,
        anchor: Person,
        other: Person,
        relationships: list[str],
        common_ancestors: list[list[PersonHandle]],
        messages: tuple[str, ...],
        revision: int,
        depth: int,
    ) -> dict[str, Any]:
        """Keep native ordering, direction and every common-ancestor occurrence."""
        p1, p2 = name_displayer.display(anchor), name_displayer.display(other)
        lines = []
        rows = []
        if anchor.handle == other.handle:
            lines.append(
                _("%(person)s and %(active_person)s are the same person.")
                % {"person": p1, "active_person": p2}
            )
        elif not relationships:
            if messages:
                lines.append(
                    _(
                        "No relationship was found in this calculation. Read the traversal warnings below before drawing a conclusion."
                    )
                )
            else:
                lines.append(
                    _("%(person)s and %(active_person)s are not related.")
                    % {"person": p2, "active_person": p1}
                )
        for relationship, common in zip(relationships, common_ancestors):
            statement = _(
                "%(person)s is the %(relationship)s of %(active_person)s."
            ) % {"person": p2, "relationship": relationship, "active_person": p1}
            names = []
            for handle in common:
                ancestor = self.db.get_person_from_handle(handle)
                label = (
                    name_displayer.display(ancestor)
                    if ancestor
                    else _("Unavailable Person")
                )
                gid = ancestor.gramps_id if ancestor else ""
                names.append(label)
                rows.append((relationship, label, gid, handle))
            if len(common) == 1 and common[0] not in (anchor.handle, other.handle):
                statement += " " + _("Their common ancestor is %s.") % names[0]
            elif len(common) == 2:
                statement += " " + _(
                    "Their common ancestors are %(ancestor1)s and %(ancestor2)s."
                ) % {"ancestor1": names[0], "ancestor2": names[1]}
            elif len(common) > 2:
                statement += (
                    " " + _("Their common ancestors are: ") + ", ".join(names) + "."
                )
            lines.append(statement)
        if messages:
            lines.extend(["", _("Traversal warnings"), *messages])
        context = _(
            "Anchor: %(anchor)s [%(anchor_id)s]\nCompared Person: %(other)s [%(other_id)s]\nSaved-record revision: %(revision)d; search depth: %(depth)d generations. All parent families and non-birth relationships are included."
        ) % {
            "anchor": p1,
            "anchor_id": anchor.gramps_id,
            "other": p2,
            "other_id": other.gramps_id,
            "revision": revision,
            "depth": depth,
        }
        return {
            "pair": (anchor.handle, other.handle),
            "text": "\n".join(lines),
            "context": context,
            "revision": revision,
            "depth": depth,
            "ancestors": rows,
        }

    def open_person(self, handle: PersonHandle) -> None:
        """Re-read and open the exact Person through the original native editor."""
        if not self.result_current():
            self.status.set_text(
                _(
                    "Saved records or calculation settings changed. Select Recalculate before opening result targets."
                )
            )
            self.update_actions()
            return
        try:
            person = self.db.get_person_from_handle(handle)
            if person is None:
                self.status.set_text(
                    _("This Person is no longer available. Select Recalculate.")
                )
                return
            EditPerson(self.dbstate, self.uistate, self.track, person)
        except WindowActiveError:
            pass
        except Exception:
            LOG.warning("Could not open the relationship result Person")
            self.status.set_text(
                _(
                    "The exact Person could not be opened. Previous results remain available."
                )
            )

    def cb_open_pair(self, button: Gtk.Button, index: int) -> None:
        """Open the anchor or comparison Person captured by the displayed result."""
        if self._result is not None:
            self.open_person(self._result["pair"][index])

    def cb_ancestor_selected(self, selection: Gtk.TreeSelection) -> None:
        """Expose full literal values for the selected ancestor occurrence."""
        model, node = selection.get_selected()
        self.ancestor_detail.set_text(
            _("%(person)s [%(id)s]\n%(relationship)s")
            % {
                "person": model[node][1],
                "id": model[node][2],
                "relationship": model[node][0],
            }
            if node is not None
            else ""
        )
        self.update_actions()

    def cb_open_ancestor(self, button: Gtk.Button) -> None:
        """Open the exact handle of the selected ancestor occurrence."""
        model, node = self.ancestors.get_selection().get_selected()
        if node is not None:
            self.open_person(model[node][3])

    def cb_ancestor_activated(
        self, tree: Gtk.TreeView, path: Gtk.TreePath, column: Gtk.TreeViewColumn
    ) -> None:
        """Use explicit row activation to open the exact ancestor."""
        if tree.get_model() is self.ancestor_model:
            self.open_person(self.ancestor_model[path][3])

    def cb_copy(self, button: Gtk.Button) -> None:
        """Copy the displayed snapshot with its captured context and freshness note."""
        if not self.same_tree() or self._result is None:
            return
        text = self._result["context"] + "\n\n" + self._result["text"]
        if not self.result_current():
            text += "\n\n" + _(
                "Retained result: saved records or calculation settings have changed since this calculation."
            )
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        self.status.set_text(
            _("The displayed result and its captured calculation context were copied.")
        )

    def connect_result_signals(self) -> None:
        """Observe saved graph/display changes and the original open-tree lifetime."""
        for source, signals, callback in (
            (self.dbstate, ("database-changed", "no-database"), self.cb_tree_changed),
            (self.uistate, ("nameformat-changed",), self.cb_saved_records),
            (
                self.db,
                tuple(
                    "person-%s" % action
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_people_changed,
            ),
            (
                self.db,
                tuple(
                    "family-%s" % action
                    for action in ("add", "update", "delete", "rebuild")
                ),
                self.cb_saved_records,
            ),
        ):
            for signal in signals:
                key = source.connect(signal, callback)
                if key is not None:
                    self._handlers.append((source, key))
        self._depth_handler = config.connect(
            "behavior.generation-depth", self.cb_saved_records
        )

    def cb_saved_records(self, *args: Any) -> None:
        """Retain complete prose and retire queued calculations and result actions."""
        if self._closed or self._retired:
            return
        self._revision += 1
        self.cancel_pending()
        self.relationship.dirtymap = True
        self.status.set_text(
            _(
                "Saved records, name display or depth changed. Previous results remain inspectable; select Recalculate."
            )
        )
        self.update_actions()

    def cb_people_changed(self, *args: Any) -> None:
        """Refresh the native chooser once after a saved Person batch."""
        self.cb_saved_records(*args)
        if self.same_tree() and not self._model_source:
            self._model_source = GLib.idle_add(self.cb_refresh_people)

    def cb_refresh_people(self) -> bool:
        """Replace the chooser and retain its exact surviving Person selection."""
        self._model_source = 0
        if not self.same_tree():
            return False
        handle = self.selected_handle()
        try:
            replacement = PersonTreeModel(self.db, self.uistate)
            self.selection.handler_block(self.changedkey)
            try:
                previous, self.model = self.model, replacement
                self.tree.set_model(replacement)
                node = replacement.get_iter_from_handle(handle) if handle else None
                if node is not None:
                    path = replacement.get_path(node)
                    self.tree.expand_to_path(path)
                    self.selection.select_path(path)
                previous.destroy()
            finally:
                self.selection.handler_unblock(self.changedkey)
            self.update_actions()
        except Exception:
            LOG.warning("Could not refresh the native relationship Person chooser")
            self.status.set_text(
                _(
                    "The Person chooser could not refresh. Reopen this tool to select current people; retained results remain inspectable."
                )
            )
        return False

    def cb_tree_changed(self, *args: Any) -> None:
        """Clear private snapshots and prevent reads from a replacement tree."""
        if self._closed or self._retired:
            return
        self._retired = True
        self.cancel_pending()
        if self._model_source:
            GLib.source_remove(self._model_source)
            self._model_source = 0
        self._result = None
        self.anchor_handle = None
        self.textbuffer.set_text("")
        self.context.set_text("")
        self.ancestor_model.clear()
        self.ancestor_detail.set_text("")
        self.tree.set_model(None)
        self.model.destroy()
        self.model = None
        self.titlelabel.set_text(_("Relationship Calculator"))
        self.title = _("Relationship Calculator")
        self.window.set_title(_("Relationship Calculator"))
        self.status.set_text(
            _(
                "The original tree closed or changed. Reopen this tool in the intended tree."
            )
        )
        self.relationship.disconnect_db_signals(self.dbstate)
        self.update_actions()

    def cb_key_press(self, obj: Gtk.TreeView, event: Gdk.EventKey) -> bool:
        """Retain the native Return shortcut for surname groups."""
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            _store, paths = self.selection.get_selected_rows()
            if paths and len(paths[0]) == 1:
                if self.tree.row_expanded(paths[0]):
                    self.tree.collapse_row(paths[0])
                else:
                    self.tree.expand_row(paths[0], False)
                return True
        return False

    def cb_help(self, button: Gtk.Button) -> None:
        """Open the original native manual section."""
        display_help(WIKI_HELP_PAGE, WIKI_HELP_SEC)

    def build_menu_names(self, obj: Any) -> tuple[str, None]:
        """Retain the original native tool menu entry."""
        return (_("Relationship Calculator tool"), None)

    def clean_up(self) -> None:
        """Release queued work, original database observers and private snapshots."""
        if self._closed:
            return
        self._closed = True
        self.cancel_pending()
        if self._model_source:
            GLib.source_remove(self._model_source)
            self._model_source = 0
        for source, key in self._handlers:
            source.disconnect(key)
        self._handlers.clear()
        config.disconnect(self._depth_handler)
        self.relationship.disconnect_db_signals(self.dbstate)
        self.selection.disconnect(self.changedkey)
        self.tree.set_model(None)
        if self.model is not None:
            self.model.destroy()
        self._result = None
        self.ancestor_model.clear()
        self.textbuffer.set_text("")
        ManagedWindow.clean_up(self)


# ------------------------------------------------------------------------
#
#
#
# ------------------------------------------------------------------------
class RelCalcOptions(tool.ToolOptions):
    """
    Defines options and provides handling interface.
    """

    def __init__(self, name, person_id=None):
        tool.ToolOptions.__init__(self, name, person_id)
