# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010    Nick Hall
# Copyright (C) 2026    ztlxltl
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
"""
Provide tagging functionality.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import logging
from bisect import insort_left
from typing import Any
from xml.sax.saxutils import escape

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Gdk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase, DbWriteBase
from gramps.gen.types import TagHandle

_ = glocale.translation.sgettext
from gramps.gen.lib import Tag
from gramps.gen.db import DbTxn
from gramps.gen.errors import HandleError
from ..dbguielement import DbGUIElement
from ..listmodel import ListModel, NOSORT, COLOR, INTEGER
from gramps.gen.const import URL_MANUAL_PAGE
from ..display import display_help
from ..dialog import ErrorDialog, QuestionDialog2
import gramps.gui.widgets.progressdialog as progressdlg
from ..uimanager import ActionGroup
from ..managedwindow import ManagedWindow
from gramps.gen.config import config

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
TAG_1 = """
      <section id='TagMenu' groups='RW'>
        <submenu>
        <attribute name="label" translatable="yes">Tag</attribute>
        %s
        </submenu>
      </section>
    """

TAG_2 = (
    """    <placeholder id='TagTool' groups='RW'>
    <child groups='RO'>
      <object class="GtkToolButton" id="TagButton">
        <property name="icon-name">gramps-tag</property>
        <property name="action-name">win.TagButton</property>
        <property name="tooltip_text" translatable="yes">"""
    """Tag selected rows</property>
        <property name="label" translatable="yes">Tag</property>
      </object>
      <packing>
        <property name="homogeneous">False</property>
      </packing>
     </child>
    </placeholder>
    """
)

TAG_3 = """
      <menu id='TagPopup' groups='RW'>
        %s
      </menu>"""

TAG_MENU = (
    """<section>
        <item>
          <attribute name="action">win.NewTag</attribute>
          <attribute name="label" translatable="yes">"""
    """New Tag...</attribute>
        </item>
        <item>
          <attribute name="action">win.OrganizeTags</attribute>
          <attribute name="label" translatable="yes">"""
    """Organize Tags...</attribute>
        </item>
        </section>
        <section>
        %s
        </section>
    """
)

WIKI_HELP_PAGE = "%s_-_Filters" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Organize_Tags_Window", "manual")
WIKI_HELP_SEC2 = _("New_Tag_dialog", "manual")


# -------------------------------------------------------------------------
#
# Tags
#
# -------------------------------------------------------------------------
class Tags(DbGUIElement):
    """
    Provide tagging functionality.
    """

    def __init__(self, uistate, dbstate):
        self.signal_map = {
            "tag-add": self._tag_add,
            "tag-delete": self._tag_delete,
            "tag-update": self._tag_update,
            "tag-rebuild": self._tag_rebuild,
        }
        DbGUIElement.__init__(self, dbstate.db)

        self.dbstate = dbstate
        self.db = dbstate.db
        self.uistate = uistate

        self.tag_id = None
        self.tag_ui = None
        self.tag_action = None
        self.__tag_list = []

        dbstate.connect("database-changed", self._db_changed)
        dbstate.connect("no-database", self.tag_disable)

        self._build_tag_menu()

    def tag_enable(self, update_menu=True):
        """
        Enables the UI and action groups for the tag menu.
        """
        self.uistate.uimanager.insert_action_group(self.tag_action)
        self.tag_id = self.uistate.uimanager.add_ui_from_string(self.tag_ui)
        if update_menu:
            self.uistate.uimanager.update_menu()

    def tag_disable(self):
        """
        Remove the UI and action groups for the tag menu.
        """
        if self.tag_id is not None:
            self.uistate.uimanager.remove_ui(self.tag_id)
            self.uistate.uimanager.remove_action_group(self.tag_action)
            self.tag_id = None

    def _db_changed(self, db):
        """
        Called when the database is changed.
        """
        self.db = db
        self._change_db(db)
        self._tag_rebuild()

    def _connect_db_signals(self):
        """
        Connect database signals defined in the signal map.
        """
        for sig in self.signal_map:
            self.callman.add_db_signal(sig, self.signal_map[sig])

    def _tag_add(self, handle_list):
        """
        Called when tags are added.
        """
        for handle in handle_list:
            tag = self.db.get_tag_from_handle(handle)
            insort_left(self.__tag_list, (tag.get_name(), handle))
        self.update_tag_menu()

    def _tag_update(self, handle_list):
        """
        Called when tags are updated.
        """
        for handle in handle_list:
            item = [item for item in self.__tag_list if item[1] == handle][0]
            self.__tag_list.remove(item)
            tag = self.db.get_tag_from_handle(handle)
            insort_left(self.__tag_list, (tag.get_name(), handle))
        self.update_tag_menu()

    def _tag_delete(self, handle_list):
        """
        Called when tags are deleted.
        """
        self.__tag_list = [
            item for item in self.__tag_list if item[1] not in handle_list
        ]
        self.update_tag_menu()

    def _tag_rebuild(self):
        """
        Called when the tag list needs to be rebuilt.
        """
        self.__tag_list = []
        if self.dbstate.is_open():
            for handle in self.db.get_tag_handles(sort_handles=True):
                tag = self.db.get_tag_from_handle(handle)
                self.__tag_list.append((tag.get_name(), tag.get_handle()))
        self.update_tag_menu()

    def update_tag_menu(self):
        """
        Re-build the menu when a tag is added or removed.
        """
        enabled = self.tag_id is not None
        if enabled:
            self.tag_disable()
        self._build_tag_menu()
        if enabled:
            self.tag_enable()

    def _build_tag_menu(self):
        """
        Builds the UI and action group for the tag menu.
        """
        actions = []

        if not self.dbstate.is_open():
            self.tag_ui = [""]
            self.tag_action = ActionGroup(name="Tag")
            return

        tag_menu = ""
        menuitem = """
        <item>
          <attribute name="action">win.%s</attribute>
          <attribute name="label">%s</attribute>
        </item>"""

        for tag_name, handle in self.__tag_list:
            tag_menu += menuitem % (
                "TAG-%s" % handle,
                _("Add tag '%s'") % escape(tag_name.replace("_", "__")),
            )
            actions.append(
                ("TAG-%s" % handle, make_callback(self.tag_selected_rows, handle))
            )
        for tag_name, handle in self.__tag_list:
            tag_menu += menuitem % (
                "R-TAG-%s" % handle,
                _("Remove tag '%s'") % escape(tag_name.replace("_", "__")),
            )
            actions.append(
                (
                    "R-TAG-%s" % handle,
                    make_callback(self.remove_tag_selected_rows, handle),
                )
            )
        tag_menu = TAG_MENU % tag_menu

        self.tag_ui = [TAG_1 % tag_menu, TAG_2, TAG_3 % tag_menu]

        actions.append(("NewTag", self.cb_new_tag))
        actions.append(("OrganizeTags", self.cb_organize_tags))
        actions.append(("TagButton", self.cb_tag_button))

        self.tag_action = ActionGroup(name="Tag")
        self.tag_action.add_actions(actions)

    def cb_tag_button(self, *args):
        """
        Display the popup menu when the toolbar button is clicked.
        """
        menu = self.uistate.uimanager.get_widget("TagPopup")
        button = self.uistate.uimanager.get_widget("TagButton")
        popup_menu = Gtk.Menu.new_from_model(menu)
        popup_menu.attach_to_widget(button, None)
        popup_menu.show_all()
        popup_menu.popup_at_widget(
            button, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None
        )

    def cb_organize_tags(self, *action, tag_handle=None):
        """
        Display the Organize Tags dialog, optionally focused on one tag.
        """
        if tag_handle is not None:
            try:
                tag = self.db.get_tag_from_handle(tag_handle)
            except HandleError:
                tag = None
            if tag is None:
                ErrorDialog(
                    _("Tag unavailable"),
                    _("This tag is no longer available. Refresh the search results."),
                    parent=getattr(self.uistate, "window", None),
                )
                return False
        OrganizeTagsDialog(self.db, self.uistate, [], tag_handle, dbstate=self.dbstate)
        return True

    def cb_edit_tag(self, tag_handle: TagHandle) -> bool:
        """Open the editor for the exact current tag when its tree is writable."""
        if self.db.readonly:
            ErrorDialog(
                _("Cannot edit tag"),
                _(
                    "This family tree is read-only. You can inspect tags, but cannot change them."
                ),
                parent=getattr(self.uistate, "window", None),
            )
            return False
        try:
            tag = self.db.get_tag_from_handle(tag_handle)
        except HandleError:
            tag = None
        if tag is None:
            ErrorDialog(
                _("Tag unavailable"),
                _("This tag is no longer available. Refresh the search results."),
                parent=getattr(self.uistate, "window", None),
            )
            return False
        editor = EditTag(self.db, self.uistate, [], tag, dbstate=self.dbstate)
        return editor.saved

    def cb_new_tag(self, *action: Any) -> None:
        """
        Create a new tag and tag the selected objects.
        """
        if self.db.readonly:
            return
        tag = Tag()
        tag.set_priority(self.db.get_number_of_tags())
        database = self.db
        editor = EditTag(
            database, self.uistate, [], tag, dbstate=self.dbstate, append_new=True
        )
        if (
            editor.saved
            and editor.return_tag is not None
            and self.dbstate.db is database
            and database.is_open()
            and not database.readonly
            and database.get_save_path() == editor._origin_path
        ):
            self.tag_selected_rows(editor.return_tag.get_handle())

    def tag_selected_rows(self, tag_handle):
        """
        Tag the selected rows with the given tag.
        """
        if self.db.readonly:
            return
        self._change_selected_row_tags(tag_handle, adding=True)

    def remove_tag_selected_rows(self, tag_handle):
        """
        Remove tag from selected rows.
        """
        if self.db.readonly:
            return
        self._change_selected_row_tags(tag_handle, adding=False)

    def _tag_operation_is_current(self, database: DbReadBase, view: Any) -> bool:
        """Check the captured tree, writability and view before each write."""
        return (
            database is self.dbstate.db
            and database is self.db
            and self.dbstate.is_open()
            and database.is_open()
            and not database.readonly
            and view is self.uistate.viewmanager.active_page
        )

    def _show_tag_operation_error(
        self,
        adding: bool,
        tag_name: str,
        outcome: str,
        error: Exception,
        focus_widget: Any | None = None,
    ) -> None:
        """Show a selectable literal error and whether transaction status is known."""
        title = _("Cannot add tag") if adding else _("Cannot remove tag")
        dialog = Gtk.MessageDialog(
            transient_for=self.uistate.window,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=title,
        )
        details = Gtk.Label(
            label=(
                (_("Tag: %s") % tag_name)
                + "\n"
                + outcome
                + "\n\n"
                + _("Details:")
                + "\n"
                + str(error)
            )
        )
        details.set_selectable(True)
        details.set_line_wrap(True)
        details.set_xalign(0.0)
        details.set_max_width_chars(90)
        dialog.get_message_area().pack_start(details, True, True, 0)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        dialog.show_all()
        try:
            dialog.run()
        finally:
            dialog.destroy()
            if focus_widget is self.uistate.viewmanager.active_page:
                focus_widget.grab_focus()

    def _change_selected_row_tags(self, tag_handle: TagHandle, adding: bool) -> None:
        """Apply one native view operation to the captured immutable selection."""
        database = self.dbstate.db
        view = self.uistate.viewmanager.active_page
        if (
            database is not self.db
            or not self.dbstate.is_open()
            or not database.is_open()
            or database.readonly
        ):
            return
        selected = tuple(view.selected_handles())
        if not selected:
            return
        try:
            tag = database.get_tag_from_handle(tag_handle)
        except Exception as tag_lookup_error:
            LOG.exception("Unable to resolve tag %s for bulk operation", tag_handle)
            self._show_tag_operation_error(
                adding,
                str(tag_handle),
                _("No changes were made because the tag could not be loaded."),
                tag_lookup_error,
                view,
            )
            return
        if not self._tag_operation_is_current(database, view):
            error = RuntimeError(
                _(
                    "The family tree or active view changed before the operation started."
                )
            )
            self._show_tag_operation_error(
                adding,
                tag.get_name(),
                _("No changes were made."),
                error,
                view,
            )
            return
        # Make the dialog modal so that the user can't start another
        # database transaction while the one setting tags is still running.
        pmon = progressdlg.ProgressMonitor(
            progressdlg.GtkProgressDialog,
            ("", self.uistate.window, Gtk.DialogFlags.MODAL),
            popup_time=2,
        )
        status = progressdlg.LongOpStatus(
            msg=_("Adding Tags") if adding else _("Removing Tags"),
            total_steps=len(selected),
            interval=len(selected) // 20,
        )
        msg = _("Tag Selection (%s)") % tag.get_name()
        failure: Exception | None = None
        outcome = ""
        try:
            pmon.add_op(status)
            if not self._tag_operation_is_current(database, view):
                raise RuntimeError(
                    _(
                        "The family tree, writability or active view changed before the operation started."
                    )
                )
            transaction = DbTxn(msg, database)
            try:
                trans = transaction.__enter__()
            except Exception as begin_error:
                LOG.exception("Unable to begin bulk tag operation")
                failure = begin_error
                outcome = _(
                    "The database could not confirm whether the transaction began. Check the current tag assignments before trying again."
                )
            else:
                try:
                    for object_handle in selected:
                        status.heartbeat()
                        if not self._tag_operation_is_current(database, view):
                            raise RuntimeError(
                                _(
                                    "The family tree, writability or active view changed during the operation."
                                )
                            )
                        if adding:
                            view.add_tag(trans, object_handle, tag_handle)
                        else:
                            view.remove_tag(trans, object_handle, tag_handle)
                    if not self._tag_operation_is_current(database, view):
                        raise RuntimeError(
                            _(
                                "The family tree, writability or active view changed before the transaction completed."
                            )
                        )
                except Exception as operation_error:
                    LOG.exception("Bulk tag operation failed")
                    try:
                        transaction.__exit__(
                            type(operation_error),
                            operation_error,
                            operation_error.__traceback__,
                        )
                    except Exception as abort_error:
                        LOG.exception("Unable to confirm bulk tag transaction abort")
                        failure = RuntimeError(
                            f"{operation_error}\n"
                            + _("Abort error:")
                            + f" {abort_error}"
                        )
                        outcome = _(
                            "The transaction abort failed. Tag assignments may be partially changed; check them before trying again."
                        )
                    else:
                        failure = operation_error
                        outcome = _(
                            "The database transaction was aborted; no tag changes were committed."
                        )
                else:
                    try:
                        transaction.__exit__(None, None, None)
                    except Exception as commit_error:
                        LOG.exception("Unable to confirm bulk tag transaction commit")
                        failure = commit_error
                        outcome = _(
                            "The transaction commit could not be confirmed. Tag assignments may have changed; check them before trying again."
                        )
        except Exception as setup_error:
            LOG.exception("Unable to set up bulk tag operation")
            failure = setup_error
            outcome = _("No database transaction was started; no changes were made.")
        finally:
            status.end()
        if failure is not None:
            self._show_tag_operation_error(
                adding, tag.get_name(), outcome, failure, view
            )


def make_callback(func, tag_handle):
    """
    Generates a callback function based off the passed arguments
    """
    return lambda x, y: func(tag_handle)


# -------------------------------------------------------------------------
#
# Organize Tags Dialog
#
# -------------------------------------------------------------------------
class OrganizeTagsDialog(ManagedWindow):
    """
    A dialog to enable the user to organize tags.
    """

    def __init__(
        self,
        db: DbWriteBase,
        uistate: Any,
        track: list,
        target_tag_handle: TagHandle | None = None,
        dbstate: Any = None,
    ) -> None:
        """Retain the native organiser and optional exact-tree editor context."""
        ManagedWindow.__init__(self, uistate, track, self.__class__, modal=True)
        # the self.top.run() below makes Gtk make it modal, so any change to
        # the previous line's "modal" would require that line to be changed
        self.db = db
        self.dbstate = dbstate
        self._origin_path = db.get_save_path()
        self.target_tag_handle = target_tag_handle
        self.namelist: Gtk.TreeView
        self.namemodel: ListModel
        self.mutation_buttons: list[Gtk.Button] = []
        self.readonly_label: Gtk.Label | None = None
        self._priority_baseline: dict[TagHandle, int] = {}
        self._priority_uncertain = False
        self._discarding_order = False
        self._catalogue_loaded = False
        self.top = self._create_dialog()
        self.set_window(self.top, None, _("Organize Tags"))
        self.setup_configs("interface.organizetagsdialog", 400, 350)
        if not config.get("behavior.immediate-warn"):
            self.get_window().set_tooltip_text(
                _("Name and colour changes save separately. Tag order saves on Close.")
            )
        self.show()
        self.run()

    # this is meaningless while it's modal, but since this ManagedWindow can
    # have an EditTag ManagedWindow child it needs a non-None second argument
    def build_menu_names(self, obj):
        return (_("Organize Tags"), " ")

    def run(self) -> None:
        """
        Run the dialog and return the result.
        """
        try:
            self._populate_model()
        except Exception as error:
            self.order_message.set_text(
                _(
                    "The tag catalogue could not be read: %s. "
                    "Use Reload Saved Order to retry."
                )
                % error
            )
            self._refresh_readonly_state()
        while True:
            # the self.top.run() makes Gtk make it modal, so any change to that
            # line would require the ManagedWindow.__init__ to be changed also
            response = self.top.run()
            if response == Gtk.ResponseType.HELP:
                display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)
                continue
            if (
                response == Gtk.ResponseType.CLOSE
                and not self._save_priorities_on_close(response)
            ):
                continue
            self._discarding_order = True
            self.close()
            break

    def _save_priorities_on_close(self, response: int) -> bool:
        """Publish a complete unchanged-catalogue order, retaining failed drafts."""
        self._refresh_readonly_state()
        if response != Gtk.ResponseType.CLOSE or not self.__priorities_changed():
            return True
        if self._priority_uncertain:
            self.order_message.set_text(
                _(
                    "Priority save completion is unconfirmed. "
                    "Discard this order and inspect saved priorities before another edit."
                )
            )
            return False
        body_complete = False
        write_attempted = False
        try:
            if not self._owner_available():
                raise RuntimeError(
                    _(
                        "The original writable Family Tree is unavailable. Your order is retained."
                    )
                )
            if getattr(self.db, "transaction", None) is not None:
                raise RuntimeError(
                    _(
                        "Another database transaction is pending. Your order is retained."
                    )
                )
            tags = {tag.get_handle(): tag for tag in self.db.iter_tags()}
            current = {handle: tag.get_priority() for handle, tag in tags.items()}
            order = [row[1] for row in self.namemodel.model]
            if (
                current != self._priority_baseline
                or len(order) != len(set(order))
                or set(order) != set(current)
            ):
                raise RuntimeError(
                    _(
                        "The tag catalogue or saved priorities changed. "
                        "Reload Saved Order before publishing this draft."
                    )
                )
            proposals = []
            for rank, handle in enumerate(order):
                if tags[handle].get_priority() != rank:
                    candidate = Tag(tags[handle])
                    candidate.set_priority(rank)
                    proposals.append(candidate)
            with DbTxn(_("Change Tag Priority"), self.db) as trans:
                if not self._owner_available():
                    raise RuntimeError(
                        _(
                            "The original Family Tree changed before priority publication."
                        )
                    )
                latest = {tag.get_handle(): tag for tag in self.db.iter_tags()}
                if {
                    handle: tag.get_priority() for handle, tag in latest.items()
                } != current:
                    raise RuntimeError(
                        _(
                            "Saved priorities changed before publication. Your order is retained."
                        )
                    )
                for proposed in proposals:
                    # Keep current names/colours if a non-priority edit occurred.
                    candidate = Tag(latest[proposed.get_handle()])
                    candidate.set_priority(proposed.get_priority())
                    write_attempted = True
                    self.db.commit_tag(candidate, trans)
                body_complete = True
        except Exception as error:
            LOG.exception("Could not complete native tag priority save")
            retryable = not body_complete
            try:
                retryable = (
                    retryable
                    and self._owner_available()
                    and getattr(self.db, "transaction", None) is None
                    and {
                        tag.get_handle(): tag.get_priority()
                        for tag in self.db.iter_tags()
                    }
                    == self._priority_baseline
                )
            except Exception:
                retryable = False
            # A conflict before any transaction is recoverable through reload;
            # it does not by itself imply an uncertain database write.
            if body_complete or (write_attempted and not retryable):
                self._priority_uncertain = True
            self.order_message.set_text(
                str(error)
                + "\n"
                + (
                    _(
                        "The earlier saved order is still present. Close retries saving only this draft."
                    )
                    if retryable
                    else (
                        _(
                            "Save completion is unconfirmed; this order will not be applied again."
                        )
                        if self._priority_uncertain
                        else _(
                            "Your order draft is retained. Reload or discard it explicitly."
                        )
                    )
                )
            )
            self._refresh_readonly_state()
            return False
        self._priority_baseline = {handle: rank for rank, handle in enumerate(order)}
        try:
            for rank, row in enumerate(self.namemodel.model):
                row[0] = rank
        except Exception as error:
            self._priority_uncertain = True
            self.order_message.set_text(
                _(
                    "The priorities were saved, but their list could not be updated: %s. "
                    "Discard this presentation draft and inspect the saved order."
                )
                % error
            )
            self._refresh_readonly_state()
            return False
        return True

    def _refresh_readonly_state(self) -> None:
        """Keep organizer controls and guidance aligned with the live tree state."""
        readonly = (
            not self._owner_available()
            or self._priority_uncertain
            or not self._catalogue_loaded
        )
        for button in self.mutation_buttons:
            button.set_sensitive(not readonly)
        if hasattr(self, "reload_order_button"):
            self.reload_order_button.set_sensitive(
                not self._priority_uncertain and self._owner_available(writable=False)
            )
        if self.readonly_label is not None:
            if readonly:
                if self._priority_uncertain:
                    guidance = _(
                        "The previous catalogue operation did not finish all stages. "
                        "Further changes are blocked; close and inspect saved tags."
                    )
                elif not self._catalogue_loaded:
                    guidance = _(
                        "Read the complete tag catalogue with Reload Saved Order before changing it."
                    )
                elif self.db.readonly:
                    guidance = _(
                        "This family tree is read-only. You can inspect tags, "
                        "but cannot change them."
                    )
                else:
                    guidance = _(
                        "The original Family Tree is unavailable. Shared tags "
                        "and priority changes cannot be saved here."
                    )
                self.readonly_label.set_text(guidance)
                self.readonly_label.show()
            else:
                self.readonly_label.hide()

    def _can_mutate(self) -> bool:
        """Refresh read-only guidance and report whether writes are allowed."""
        self._refresh_readonly_state()
        return (
            self._owner_available()
            and not self._priority_uncertain
            and self._catalogue_loaded
        )

    def _owner_available(self, writable: bool = True) -> bool:
        """Require the original organiser tree before shared-tag mutations."""
        try:
            return (
                self.db.is_open()
                and (not writable or not self.db.readonly)
                and self.db.get_save_path() == self._origin_path
                and (self.dbstate is None or self.dbstate.db is self.db)
            )
        except Exception:
            return False

    def __priorities_changed(self):
        """
        Return True if the tag priorities have changed else return False.
        """
        priorities = [row[0] for row in self.namemodel.model]
        return priorities != list(range(len(self.namemodel.model)))

    def __change_tag_priority(self, trans):
        """
        Change the priority of the tags.  The order of the list corresponds to
        the priority of the tags.  The top tag in the list is the highest
        priority tag.
        """
        if not self._can_mutate():
            return
        for new_priority, row in enumerate(self.namemodel.model):
            if row[0] != new_priority:
                row[0] = new_priority
                tag = self.db.get_tag_from_handle(row[1])
                if tag:
                    tag.set_priority(new_priority)
                    self.db.commit_tag(tag, trans)

    def _populate_model(self) -> None:
        """
        Populate the model.
        """
        tags = []
        for tag in self.db.iter_tags():
            tags.append(
                (tag.get_priority(), tag.get_handle(), tag.get_name(), tag.get_color())
            )

        rows = sorted(tags)
        if (
            not self.db.is_open()
            or (self.dbstate is not None and self.dbstate.db is not self.db)
            or self.db.get_save_path() != self._origin_path
        ):
            raise RuntimeError(
                _("The original Family Tree changed before reading the tag catalogue.")
            )
        self.namemodel.clear()
        for row in rows:
            self.namemodel.add(row)
        self._priority_baseline = {row[1]: row[0] for row in rows}
        self._catalogue_loaded = True
        self._select_target_tag()
        self._refresh_readonly_state()

    def cb_reload_order(self, button: Gtk.Button) -> None:
        """Read current saved order only after deliberate draft-discard consent."""
        if self._priority_uncertain:
            return
        if (
            self.__priorities_changed()
            and not QuestionDialog2(
                _("Reload Saved Order?"),
                _(
                    "Reload replaces your unpublished tag order. Name and colour saves remain."
                ),
                _("_Reload"),
                _("_Keep Draft"),
                parent=self.window,
            ).run()
        ):
            return
        try:
            self._populate_model()
            self.order_message.set_text("")
            self._refresh_readonly_state()
        except Exception as error:
            self.order_message.set_text(
                _("The saved order could not be read: %s") % error
            )

    def close(self, *args: Any) -> bool:
        """Confirm window-close discard while leaving immediate tag saves intact."""
        if (
            not self._discarding_order
            and self.namemodel is not None
            and self.__priorities_changed()
            and getattr(self, "opened", False)
        ):
            if not QuestionDialog2(
                _("Discard Unpublished Tag Order?"),
                _(
                    "Name and colour saves remain. Only this unpublished order will be discarded."
                ),
                _("_Discard Order"),
                _("_Keep Draft"),
                parent=self.window,
            ).run():
                return True
        ManagedWindow.close(self, *args)
        return False

    def _select_target_tag(self):
        """Select, reveal and focus the exact requested tag handle."""
        if self.target_tag_handle is not None:
            for index, row in enumerate(self.namemodel.model):
                if row[1] == self.target_tag_handle:
                    path = Gtk.TreePath.new_from_indices([index])
                    self.namelist.get_selection().select_path(path)
                    self.namelist.scroll_to_cell(path)
                    self.namelist.grab_focus()
                    return True
        return False

    def _create_dialog(self):
        """
        Create a dialog box to organize tags.
        """
        # pylint: disable-msg=E1101
        top = Gtk.Dialog(transient_for=self.parent_window)
        top.vbox.set_spacing(5)
        label = Gtk.Label(
            label='<span size="larger" weight="bold">%s</span>' % _("Organize Tags")
        )
        label.set_use_markup(True)
        top.vbox.pack_start(label, 0, 0, 5)
        self.readonly_label = Gtk.Label(xalign=0)
        self.readonly_label.set_line_wrap(True)
        self.readonly_label.set_no_show_all(True)
        top.vbox.pack_start(self.readonly_label, False, False, 5)
        self.order_message = Gtk.Label(xalign=0)
        self.order_message.set_line_wrap(True)
        self.order_message.set_selectable(True)
        top.vbox.pack_start(self.order_message, False, False, 5)
        self.reload_order_button = Gtk.Button.new_with_mnemonic(
            _("_Reload Saved Order")
        )
        self.reload_order_button.connect("clicked", self.cb_reload_order)
        top.vbox.pack_start(self.reload_order_button, False, False, 5)
        top.add_button(_("_Discard Order and Close"), Gtk.ResponseType.REJECT)
        box = Gtk.Box()
        top.vbox.pack_start(box, 1, 1, 5)

        name_titles = [
            ("", NOSORT, 20, INTEGER),  # Priority
            ("", NOSORT, 100),  # Handle
            (_("Name"), NOSORT, 200),
            (_("Color"), NOSORT, 50, COLOR),
        ]
        self.namelist = Gtk.TreeView()
        self.namelist.get_accessible().set_name(_("Tags in priority order"))
        self.namemodel = ListModel(self.namelist, name_titles)

        slist = Gtk.ScrolledWindow()
        slist.add(self.namelist)
        slist.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        box.pack_start(slist, 1, 1, 5)
        bbox = Gtk.ButtonBox(orientation=Gtk.Orientation.VERTICAL)
        bbox.set_layout(Gtk.ButtonBoxStyle.START)
        bbox.set_spacing(6)
        up = Gtk.Button.new_with_mnemonic(_("_Up"))
        down = Gtk.Button.new_with_mnemonic(_("_Down"))
        add = Gtk.Button.new_with_mnemonic(_("_Add"))
        edit = Gtk.Button.new_with_mnemonic(_("_Edit"))
        remove = Gtk.Button.new_with_mnemonic(_("_Remove"))
        up.connect("clicked", self.cb_up_clicked)
        down.connect("clicked", self.cb_down_clicked)
        add.connect("clicked", self.cb_add_clicked, top)
        edit.connect("clicked", self.cb_edit_clicked, top)
        remove.connect("clicked", self.cb_remove_clicked, top)
        self.mutation_buttons = [up, down, add, edit, remove]
        top.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        top.add_button(_("_Help"), Gtk.ResponseType.HELP)
        bbox.add(up)
        bbox.add(down)
        bbox.add(add)
        bbox.add(edit)
        bbox.add(remove)
        box.pack_start(bbox, 0, 0, 5)
        self._refresh_readonly_state()
        return top

    def cb_up_clicked(self, obj):
        """
        Move the current selection up one row.
        """
        if not self._can_mutate():
            return
        row = self.namemodel.get_selected_row()
        self.namemodel.move_up(row)

    def cb_down_clicked(self, obj):
        """
        Move the current selection down one row.
        """
        if not self._can_mutate():
            return
        row = self.namemodel.get_selected_row()
        self.namemodel.move_down(row)

    def cb_add_clicked(self, button: Gtk.Button, top: Gtk.Dialog) -> None:
        """
        Create a new tag.
        """
        if not self._can_mutate():
            return
        tag = Tag()
        tag.set_priority(self.db.get_number_of_tags())
        editor = EditTag(
            self.db,
            self.uistate,
            self.track,
            tag,
            dbstate=self.dbstate,
            append_new=True,
        )
        if editor.saved and editor.return_tag is not None and self._owner_available():
            tag = editor.return_tag
            self._priority_baseline[tag.get_handle()] = tag.get_priority()
            self.namemodel.add(
                (tag.get_priority(), tag.get_handle(), tag.get_name(), tag.get_color())
            )

    def cb_edit_clicked(self, button: Gtk.Button, top: Gtk.Dialog) -> None:
        """
        Edit the color of an existing tag.
        """
        if not self._can_mutate():
            return
        store, iter_ = self.namemodel.get_selected()
        if iter_ is None:
            return

        tag = self.db.get_tag_from_handle(store.get_value(iter_, 1))
        if tag is None:
            return
        editor = EditTag(self.db, self.uistate, self.track, tag, dbstate=self.dbstate)
        if (
            editor.saved
            and editor.return_tag is not None
            and self._owner_available()
            and store is self.namemodel.model
        ):
            for row in store:
                if row[1] == editor.return_tag.get_handle():
                    row[2] = editor.return_tag.get_name()
                    row[3] = editor.return_tag.get_color()
                    break

    def cb_remove_clicked(self, button, top):
        """
        Remove the selected tag.
        """
        if not self._can_mutate():
            return
        store, iter_ = self.namemodel.get_selected()
        if iter_ is None:
            return
        tag_handle = store.get_value(iter_, 1)
        tag_name = store.get_value(iter_, 2)

        yes_no = QuestionDialog2(
            _("Remove tag '%s'?") % tag_name,
            _(
                "The tag definition will be removed.  The tag will be also "
                "removed from all objects in the database."
            ),
            _("Yes"),
            _("No"),
            parent=self.window,
        )
        prompt = yes_no.run()
        if prompt and self._can_mutate():
            fnc = {
                "Person": (self.db.get_person_from_handle, self.db.commit_person),
                "Family": (self.db.get_family_from_handle, self.db.commit_family),
                "Event": (self.db.get_event_from_handle, self.db.commit_event),
                "Place": (self.db.get_place_from_handle, self.db.commit_place),
                "Source": (self.db.get_source_from_handle, self.db.commit_source),
                "Citation": (self.db.get_citation_from_handle, self.db.commit_citation),
                "Repository": (
                    self.db.get_repository_from_handle,
                    self.db.commit_repository,
                ),
                "Media": (self.db.get_media_from_handle, self.db.commit_media),
                "Note": (self.db.get_note_from_handle, self.db.commit_note),
                "DNATest": (self.db.get_dnatest_from_handle, self.db.commit_dnatest),
                "DNAMatch": (
                    self.db.get_dnamatch_from_handle,
                    self.db.commit_dnamatch,
                ),
            }

            links = [link for link in self.db.find_backlink_handles(tag_handle)]
            unsupported = sorted(
                {classname for classname, _handle in links if classname not in fnc}
            )
            if unsupported:
                ErrorDialog(
                    _("Cannot remove tag"),
                    _(
                        "This tag is assigned to record types that cannot be "
                        "updated: %s. No changes were made."
                    )
                    % ", ".join(unsupported),
                    parent=self.window,
                )
                return
            # Make the dialog modal so that the user can't start another
            # database transaction while the one removing tags is still running.
            pmon = progressdlg.ProgressMonitor(
                progressdlg.GtkProgressDialog,
                ("", self.parent_window, Gtk.DialogFlags.MODAL),
                popup_time=2,
            )
            status = progressdlg.LongOpStatus(
                msg=_("Removing Tags"),
                total_steps=len(links),
                interval=len(links) // 20,
            )
            pmon.add_op(status)

            msg = _("Delete Tag (%s)") % tag_name
            self.namemodel.remove(iter_)
            try:
                with DbTxn(msg, self.db) as trans:
                    for classname, handle in links:
                        status.heartbeat()
                        obj = fnc[classname][0](handle)  # get from handle
                        obj.remove_tag(tag_handle)
                        fnc[classname][1](obj, trans)  # commit

                    self.db.remove_tag(tag_handle, trans)
                    self.__change_tag_priority(trans)
            except Exception as error:
                LOG.exception("Unable to remove tag %s", tag_name)
                self._priority_uncertain = True
                self.order_message.set_text(
                    _("Tag removal completion is unconfirmed: %s") % error
                )
                self._refresh_readonly_state()
                try:
                    self._populate_model()
                except Exception as read_error:
                    self.order_message.set_text(
                        _(
                            "Tag removal completion is unconfirmed: %(error)s\n"
                            "The saved catalogue could not be read: %(read)s"
                        )
                        % {"error": str(error), "read": str(read_error)}
                    )
                ErrorDialog(
                    _("Cannot remove tag"),
                    _(
                        "Tag removal did not report completion. Changes may have been saved. "
                        "Further catalogue changes are blocked; close and inspect the saved tags."
                    ),
                    parent=self.window,
                )
            else:
                self._populate_model()
            finally:
                status.end()


# -------------------------------------------------------------------------
#
# Tag editor
#
# -------------------------------------------------------------------------
class EditTag(ManagedWindow):
    """
    A dialog to enable the user to create a new tag.
    """

    def __init__(
        self,
        db: DbWriteBase,
        uistate: Any,
        track: list,
        tag: Tag,
        dbstate: Any = None,
        append_new: bool = False,
    ) -> None:
        """Edit a detached tag and publish only a confirmed native save."""
        self.tag = Tag(tag)
        self._output_tag: Tag | None = tag
        self._caller_baseline = tag.serialize()
        self._baseline = self.tag.serialize()
        self._dbstate = dbstate
        self._origin_path = db.get_save_path()
        self._append_new = append_new
        self._save_uncertain = False
        self.saved = False
        self.return_tag: Tag | None = None
        self._state_connections = []
        if self.tag.get_handle():
            self.title = _("Tag: %s") % self.tag.get_name()
        else:
            self.title = _("New Tag")
        ManagedWindow.__init__(self, uistate, track, self.__class__, modal=True)
        # the self.top.run() below makes Gtk make it modal, so any change to
        # the previous line's "modal" would require that line to be changed
        self.db = db
        self.entry: Gtk.Entry
        self.color: Gtk.ColorButton
        self.top = self._create_dialog()
        self.set_window(self.top, None, self.title)
        self.setup_configs("interface.edittag", 320, 100)
        if dbstate is not None:
            for signal in ("database-changed", "no-database"):
                self._state_connections.append(
                    dbstate.connect(signal, self.cb_tree_changed)
                )
        self.show()
        self.run()

    def build_menu_names(self, obj):  # this is meaningless while it's modal
        return (self.title, None)

    def run(self) -> None:
        """
        Run the dialog and return the result.
        """
        while True:
            # the self.top.run() makes Gtk make it modal, so any change to that
            # line would require the ManagedWindow.__init__ to be changed also
            response = self.top.run()
            if response == Gtk.ResponseType.HELP:
                display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC2)
                continue
            if response == Gtk.ResponseType.OK and not self._save():
                continue
            self.close()
            break

    def _require_owner(self) -> None:
        """Require the original open writable tree for tag publication."""
        if (
            not self.db.is_open()
            or self.db.readonly
            or self.db.get_save_path() != self._origin_path
            or (self._dbstate is not None and self._dbstate.db is not self.db)
        ):
            raise RuntimeError(
                _("The original writable Family Tree is no longer available.")
            )

    def _draft(self) -> Tag:
        """Capture name and native RGB values without mutating the supplied Tag."""
        candidate = Tag(self.tag)
        candidate.set_name(str(self.entry.get_text()))
        rgba = self.color.get_rgba()
        hexval = "#%02x%02x%02x" % (
            int(rgba.red * 255),
            int(rgba.green * 255),
            int(rgba.blue * 255),
        )
        candidate.set_color(hexval)
        return candidate

    def _save(self) -> bool:
        """Validate and save once, retaining conflicts or uncertain outcomes."""
        if self._save_uncertain:
            self.message.set_text(
                _(
                    "The previous save outcome is unconfirmed. "
                    "Close this editor and inspect the saved tag before another edit."
                )
            )
            return False
        try:
            candidate = self._draft()
        except Exception as error:
            self.message.set_text(_("The tag draft could not be read: %s") % error)
            return False
        if not candidate.get_name():
            self.message.set_text(_("The tag name cannot be empty."))
            self.entry.grab_focus()
            return False
        try:
            self._require_owner()
            if getattr(self.db, "transaction", None) is not None:
                raise RuntimeError(
                    _("Another database transaction is pending. Try after it finishes.")
                )
            if candidate.get_handle():
                original = self.db.get_tag_from_handle(candidate.get_handle())
                if original is None or original.serialize() != self._baseline:
                    raise RuntimeError(
                        _(
                            "This tag changed or was removed. Reload Saved Tag "
                            "before replacing its name or colour."
                        )
                    )
            elif self._append_new:
                candidate.set_priority(self.db.get_number_of_tags())
            self._require_owner()
        except Exception as error:
            self.message.set_text(str(error))
            return False

        body_complete = False
        write_attempted = False
        try:
            if not candidate.get_handle() or candidate.serialize() != self._baseline:
                msg = (
                    _("Edit Tag (%s)") if candidate.get_handle() else _("Add Tag (%s)")
                ) % candidate.get_name()
                with DbTxn(msg, self.db) as trans:
                    self._require_owner()
                    if self.tag.get_handle():
                        current = self.db.get_tag_from_handle(self.tag.get_handle())
                        if current is None or current.serialize() != self._baseline:
                            raise RuntimeError(
                                _("The saved tag changed before publication.")
                            )
                    write_attempted = True
                    if candidate.get_handle():
                        self.db.commit_tag(candidate, trans)
                    else:
                        self.db.add_tag(candidate, trans)
                    body_complete = True
        except Exception as error:
            LOG.exception("Could not complete native tag save")
            retryable = not body_complete and self._matches_original_after_failure(
                candidate, write_attempted
            )
            self._save_uncertain = not retryable
            self.save_button.set_sensitive(retryable)
            self.reload_button.set_sensitive(retryable)
            guidance = (
                _(
                    "The stored tag still matches the original. Your draft is "
                    "retained; choose OK to retry."
                )
                if retryable
                else _(
                    "The save outcome is unconfirmed and changes may have been saved. "
                    "Close this editor and inspect the saved tag before another edit."
                )
            )
            self.message.set_text(str(error) + "\n" + guidance)
            return False

        self.saved = True
        self.tag = Tag(candidate)
        self.return_tag = Tag(candidate)
        self._baseline = candidate.serialize()
        if (
            self._output_tag is not None
            and self._output_tag.serialize() == self._caller_baseline
        ):
            self._output_tag.unserialize(candidate.serialize())
        return True

    def _matches_original_after_failure(self, candidate: Tag, attempted: bool) -> bool:
        """Allow explicit retry only when a fresh read shows no tag publication."""
        try:
            self._require_owner()
            if getattr(self.db, "transaction", None) is not None:
                return False
            handle = self.tag.get_handle()
            if handle:
                current = self.db.get_tag_from_handle(handle)
                return current is not None and current.serialize() == self._baseline
            if not attempted:
                return True
            return (
                bool(candidate.get_handle())
                and self.db.get_tag_from_handle(candidate.get_handle()) is None
            )
        except Exception:
            return False

    def cb_reload_saved(self, button: Gtk.Button) -> None:
        """Reload an exact saved tag after confirming draft replacement."""
        if self._save_uncertain or not self.tag.get_handle():
            return
        try:
            self._require_owner()
            current = self.db.get_tag_from_handle(self.tag.get_handle())
            if current is None:
                raise HandleError(_("This tag is no longer available."))
            snapshot = current.serialize()
            if self._draft().serialize() != self._baseline:
                if not QuestionDialog2(
                    _("Reload Saved Tag?"),
                    _("Reload replaces your unpublished name and colour changes."),
                    _("_Reload"),
                    _("_Keep Draft"),
                    parent=self.window,
                ).run():
                    return
            self._require_owner()
            latest = self.db.get_tag_from_handle(self.tag.get_handle())
            if latest is None or latest.serialize() != snapshot:
                raise RuntimeError(
                    _("The saved tag changed while reloading. Your draft was retained.")
                )
            rgba = Gdk.RGBA()
            if not rgba.parse(latest.get_color()):
                raise ValueError(_("The saved tag colour could not be read."))
            self.entry.set_text(latest.get_name())
            self.color.set_rgba(rgba)
            self.tag = Tag(latest)
            self._baseline = latest.serialize()
            self.message.set_text("")
        except Exception as error:
            self.message.set_text(str(error))

    def cb_tree_changed(self, *args: Any) -> None:
        """Retain the draft while disabling saves for an unavailable original tree."""
        try:
            self._require_owner()
        except Exception as error:
            self.save_button.set_sensitive(False)
            self.reload_button.set_sensitive(False)
            self.message.set_text(str(error))
        else:
            self.save_button.set_sensitive(not self._save_uncertain)
            self.reload_button.set_sensitive(
                not self._save_uncertain and bool(self.tag.get_handle())
            )

    def close(self, *args: Any) -> None:
        """Disconnect exact-tree observers and discard an unpublished draft."""
        if self._dbstate is not None:
            for key in self._state_connections:
                self._dbstate.disconnect(key)
        self._state_connections.clear()
        if not self.saved:
            self.tag = Tag()
        self._output_tag = None
        ManagedWindow.close(self, *args)

    def _create_dialog(self) -> Gtk.Dialog:
        """
        Create a dialog box to enter a new tag.
        """
        # pylint: disable-msg=E1101
        top = Gtk.Dialog(transient_for=self.parent_window)
        top.vbox.set_spacing(5)

        hbox = Gtk.Box()
        top.vbox.pack_start(hbox, False, False, 10)

        label = Gtk.Label.new_with_mnemonic(_("Tag _Name:"))
        self.entry = Gtk.Entry()
        label.set_mnemonic_widget(self.entry)
        self.entry.set_hexpand(True)
        self.entry.set_text(self.tag.get_name())
        self.color = Gtk.ColorButton()
        self.color.get_accessible().set_name(_("Tag colour"))
        rgba = Gdk.RGBA()
        rgba.parse(self.tag.get_color())
        self.color.set_rgba(rgba)
        title = _("%(title)s - Gramps") % {"title": _("Pick a Color")}
        self.color.set_title(title)
        hbox.pack_start(label, False, False, 5)
        hbox.pack_start(self.entry, True, True, 5)
        hbox.pack_start(self.color, False, False, 5)
        self.message = Gtk.Label(xalign=0)
        self.message.set_line_wrap(True)
        self.message.set_selectable(True)
        top.vbox.pack_start(self.message, False, False, 5)
        self.reload_button = Gtk.Button.new_with_mnemonic(_("_Reload Saved Tag"))
        self.reload_button.set_sensitive(bool(self.tag.get_handle()))
        self.reload_button.connect("clicked", self.cb_reload_saved)
        top.vbox.pack_start(self.reload_button, False, False, 5)

        readonly = bool(self.db.readonly)
        self.entry.set_sensitive(not readonly)
        self.color.set_sensitive(not readonly)
        if readonly:
            guidance = Gtk.Label(
                label=_(
                    "This family tree is read-only. You can inspect tags, "
                    "but cannot change them."
                ),
                xalign=0,
            )
            guidance.set_line_wrap(True)
            top.vbox.pack_start(guidance, False, False, 5)

        top.add_button(_("_Help"), Gtk.ResponseType.HELP)
        top.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.save_button = top.add_button(_("_OK"), Gtk.ResponseType.OK)
        self.save_button.set_sensitive(not readonly)
        self.reload_button.set_sensitive(not readonly and bool(self.tag.get_handle()))
        return top
