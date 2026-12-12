#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
#               2008-2009  Benny Malengier
#               2009       Gary Burton
#               2010       Michiel D. Nauta
# Copyright (C) 2011       Tim G L Lyons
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

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
from gi.repository import GObject
from copy import copy, deepcopy
import html
import logging
from typing import Any, Literal

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gen.const import URL_MANUAL_SECT3
from gramps.gen.config import config
from gramps.gen.display.name import displayer as name_displayer
from .editsecondary import EditSecondary
from gramps.gen.lib import Name, NoteType
from .displaytabs import GrampsTab, CitationEmbedList, NoteTab, SurnameTab
from ..widgets import (
    MonitoredEntry,
    MonitoredMenu,
    MonitoredDate,
    MonitoredDataType,
    PrivacyButton,
)
from ..glade import Glade
from gramps.gen.errors import ValidationError
from ..dialog import ErrorDialog

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Classes
#
# -------------------------------------------------------------------------

WIKI_HELP_PAGE = URL_MANUAL_SECT3


class GeneralNameTab(GrampsTab):
    """
    This class provides the tabpage of the general name tab
    """

    def __init__(self, dbstate, uistate, track, name, widget):
        """
        @param dbstate: The database state. Contains a reference to
        the database, along with other state information. The GrampsTab
        uses this to access the database and to pass to and created
        child windows (such as edit dialogs).
        @type dbstate: DbState
        @param uistate: The UI state. Used primarily to pass to any created
        subwindows.
        @type uistate: DisplayState
        @param track: The window tracking mechanism used to manage windows.
        This is only used to pass to generted child windows.
        @type track: list
        @param name: Notebook label name
        @type name: str/unicode
        @param widget: widget to be shown in the tab
        @type widge: gtk widget
        """
        GrampsTab.__init__(self, dbstate, uistate, track, name)
        eventbox = Gtk.EventBox()
        eventbox.add(widget)
        self.pack_start(eventbox, True, True, 0)
        self._set_label(show_image=False)
        widget.connect("key_press_event", self.key_pressed)
        self.show_all()

    def is_empty(self):
        """
        Override base class
        """
        return False


# -------------------------------------------------------------------------
#
# EditName class
#
# -------------------------------------------------------------------------
class EditName(EditSecondary):
    def __init__(self, dbstate, uistate, track, name, callback):
        EditSecondary.__init__(self, dbstate, uistate, track, name, callback)

    def _local_init(self) -> None:
        """Build the native Name pages and retain exact grouping ownership."""
        self._origin_db = self.db
        self._origin_path = self.db.get_save_path()
        self._grouping_ready = False
        self._grouping_busy = False
        self._accepting = False
        self._callback_attempted = False
        self._name_accepted = False
        self.top = Glade()

        self.set_window(self.top.toplevel, None, _("Name Editor"))
        self.setup_configs("interface.name", 600, 350)

        tblgnam = self.top.get_object("table23")
        notebook = self.top.get_object("notebook")
        self.surntab = SurnameTab(
            self.dbstate,
            self.uistate,
            self.track,
            self.obj,
            "name_editor_surnames",
            top_label=None,
        )
        # recreate start page as GrampsTab
        notebook.remove_page(0)
        self.gennam = GeneralNameTab(
            self.dbstate, self.uistate, self.track, _("_General"), tblgnam
        )
        self.grouping_message = Gtk.Label(xalign=0)
        self.grouping_message.set_line_wrap(True)
        self.grouping_message.set_selectable(True)
        self.gennam.pack_start(self.grouping_message, False, False, 0)

        self.original_group_as = self.obj.get_group_as()
        self.original_group_set = not (self.original_group_as == "")
        self._grouping_mode = "local" if self.original_group_set else "inherit"
        srn = self.obj.get_primary_surname().get_surname()
        self._get_global_grouping(srn)

        self.group_over = self.top.get_object("group_over")
        self.group_over.connect("toggled", self.cb_group_over_toggled)
        self.group_over.set_sensitive(not self.db.readonly)

        self.toggle_dirty = False

    def _post_init(self) -> None:
        """if there is override, set the override toggle active"""
        hbox_surn = self.top.get_object("hboxmultsurnames")
        hbox_surn.pack_start(self.surntab, True, True, 0)
        hbox_surn.set_size_request(-1, int(config.get("interface.surname-box-height")))

        if self.original_group_set:
            self.group_over.set_active(True)
        else:
            # The glade file correctly sets group_as widget editable=False.
            # At this stage of initialization self.group_as.obj.get_editable()
            # is however still true, correct that.
            self.group_as.enable(False)
        self._grouping_ready = True
        self.surntab.on_change = self.cb_surname_changed
        self.cb_surname_changed()

    def _connect_signals(self):
        self.define_cancel_button(self.top.get_object("button119"))
        self.define_help_button(
            self.top.get_object("button131"), WIKI_HELP_PAGE, _("Name_Editor", "manual")
        )
        self.define_ok_button(self.top.get_object("button118"), self.cb_save)

    def _validate_call(self, widget, text):
        """a callname must be a part of the given name, see if this is the
        case"""
        validcall = self.given_field.obj.get_text().split()
        dummy = copy(validcall)
        for item in dummy:
            validcall += item.split("-")
        if text in validcall:
            return
        return ValidationError(
            _("Call name must be the given name that " "is normally used.")
        )

    def _setup_fields(self):
        self.group_as = MonitoredEntry(
            self.top.get_object("group_as"),
            self.obj.set_group_as,
            self.obj.get_group_as,
            self.db.readonly,
            changed=self.cb_group_text_changed,
        )

        if not self.original_group_set:
            if self.global_group_set:
                self.group_as.force_value(self.global_group_as)
            else:
                self.group_as.force_value(self.obj.get_primary_surname().get_surname())

        format_list = [
            (name, number)
            for (number, name, fmt_str, act) in name_displayer.get_name_format(
                also_default=True
            )
        ]
        available_ids = {number for name, number in format_list}
        saved_formats = {
            number: name
            for number, name, fmt_str, active in name_displayer.get_name_format(
                also_default=True, only_active=False
            )
        }
        for number in (self.obj.get_sort_as(), self.obj.get_display_as()):
            if number in available_ids:
                continue
            label = (
                _("Inactive format %(id)s: %(name)s (uses default)")
                % {"id": number, "name": saved_formats[number]}
                if number in saved_formats
                else _("Unavailable format %(id)s (uses default)") % {"id": number}
            )
            format_list.append((label, number))
            available_ids.add(number)

        self.sort_as = MonitoredMenu(
            self.top.get_object("sort_as"),
            self.obj.set_sort_as,
            self.obj.get_sort_as,
            format_list,
            self.db.readonly,
        )

        self.display_as = MonitoredMenu(
            self.top.get_object("display_as"),
            self.obj.set_display_as,
            self.obj.get_display_as,
            format_list,
            self.db.readonly,
        )

        self.given_field = MonitoredEntry(
            self.top.get_object("given_name"),
            self.obj.set_first_name,
            self.obj.get_first_name,
            self.db.readonly,
        )

        self.call_field = MonitoredEntry(
            self.top.get_object("call"),
            self.obj.set_call_name,
            self.obj.get_call_name,
            self.db.readonly,
        )
        self.call_field.connect("validate", self._validate_call)
        # force validation now with initial entry
        self.call_field.obj.validate(force=True)

        self.title_field = MonitoredEntry(
            self.top.get_object("title_field"),
            self.obj.set_title,
            self.obj.get_title,
            self.db.readonly,
        )

        self.suffix_field = MonitoredEntry(
            self.top.get_object("suffix"),
            self.obj.set_suffix,
            self.obj.get_suffix,
            self.db.readonly,
        )

        self.nick = MonitoredEntry(
            self.top.get_object("nickname"),
            self.obj.set_nick_name,
            self.obj.get_nick_name,
            self.db.readonly,
        )

        self.famnick = MonitoredEntry(
            self.top.get_object("familynickname"),
            self.obj.set_family_nick_name,
            self.obj.get_family_nick_name,
            self.db.readonly,
        )

        # self.surname_field = MonitoredEntry(
        #    self.top.get_object("alt_surname"),
        #    self.obj.set_surname,
        #    self.obj.get_surname,
        #    self.db.readonly,
        #    autolist=self.db.get_surname_list() if not self.db.readonly else [],
        #    changed=self.update_group_as)

        self.date = MonitoredDate(
            self.top.get_object("date_entry"),
            self.top.get_object("date_stat"),
            self.obj.get_date_object(),
            self.uistate,
            self.track,
            self.db.readonly,
        )

        self.obj_combo = MonitoredDataType(
            self.top.get_object("ntype"),
            self.obj.set_type,
            self.obj.get_type,
            self.db.readonly,
            self.db.get_name_types(),
        )

        self.privacy = PrivacyButton(
            self.top.get_object("priv"), self.obj, self.db.readonly
        )

    def _create_tabbed_pages(self):
        notebook = self.top.get_object("notebook")

        self._add_tab(notebook, self.gennam)
        self.track_ref_for_deletion("gennam")

        self.srcref_list = CitationEmbedList(
            self.dbstate,
            self.uistate,
            self.track,
            self.obj.get_citation_list(),
            "name_editor_citations",
        )
        self._add_tab(notebook, self.srcref_list)
        self.track_ref_for_deletion("srcref_list")

        self.note_tab = NoteTab(
            self.dbstate,
            self.uistate,
            self.track,
            self.obj.get_note_list(),
            "name_editor_notes",
            notetype=NoteType.PERSONNAME,
        )
        self._add_tab(notebook, self.note_tab)
        self.track_ref_for_deletion("note_tab")

        self._setup_notebook_tabs(notebook)

    def _get_global_grouping(self, srn: str) -> None:
        """Stage the current surname's complete mapping before publishing it."""
        mapping = self.db.get_name_group_mapping(srn)
        self._grouping_surname = srn
        self._global_mapping_baseline = mapping
        self.global_group_as = mapping
        if srn == self.global_group_as:
            self.global_group_as = None
            self.global_group_set = False
        else:
            self.global_group_set = True

    def build_menu_names(self, name):
        if name:
            ntext = name_displayer.display_name(name)
            submenu_label = _("%(str1)s: %(str2)s") % {"str1": _("Name"), "str2": ntext}
        else:
            submenu_label = _("New Name")
        menu_label = _("Name Editor")
        return (menu_label, submenu_label)

    def _require_grouping_owner(self, writable: bool = True) -> None:
        """Require the original tree before accepting Name or shared grouping."""
        if (
            self.dbstate is None
            or self.dbstate.db is not self._origin_db
            or self.db is not self._origin_db
            or not self.db.is_open()
            or self.db.get_save_path() != self._origin_path
            or (writable and self.db.readonly)
        ):
            raise RuntimeError(
                _("The original Family Tree is unavailable or cannot be changed.")
            )

    def cb_surname_changed(self, obj: Any = None) -> None:
        """Refresh inherited grouping while retaining an explicit local choice."""
        if not self._grouping_ready or self._grouping_busy:
            return
        try:
            self._require_grouping_owner(writable=False)
            surname = self.obj.get_primary_surname().get_surname()
            self._get_global_grouping(surname)
            self._grouping_busy = True
            try:
                if self._grouping_mode == "inherit":
                    self.group_over.set_active(self.global_group_set)
                    self.group_as.force_value(
                        self.global_group_as if self.global_group_set else surname
                    )
                elif self._grouping_mode == "off":
                    self.group_over.set_active(False)
                    self.group_as.force_value(
                        self.global_group_as
                        if self.original_group_set and self.global_group_set
                        else surname
                    )
                self.group_as.enable(
                    self.group_over.get_active() and not self.db.readonly
                )
            finally:
                self._grouping_busy = False
            self.grouping_message.set_text("")
        except Exception as error:
            self.grouping_message.set_text(
                _("Name grouping could not be read: %s") % error
            )

    def update_group_as(self, obj: Any = None) -> None:
        """Retain the original surname-change callback entry point."""
        self.cb_surname_changed(obj)

    def cb_group_text_changed(self, obj: Any) -> None:
        """Keep a deliberate local grouping when another surname becomes primary."""
        if (
            self._grouping_ready
            and not self._grouping_busy
            and self.group_over.get_active()
        ):
            self._grouping_mode = "local"
            self.toggle_dirty = False

    def cb_group_over_toggled(self, obj: Gtk.ToggleButton) -> None:
        """Apply the override choice without re-enabling read-only controls."""
        if self._grouping_busy:
            return
        if self._grouping_ready:
            self._grouping_mode = "local" if obj.get_active() else "off"
            self.toggle_dirty = False
            self.cb_surname_changed()
        elif hasattr(self, "group_as"):
            self.group_as.enable(obj.get_active() and not self.db.readonly)

    def on_group_over_toggled(self, obj: Gtk.ToggleButton) -> None:
        """Retain the original override callback entry point."""
        self.cb_group_over_toggled(obj)

    def cb_save(self, *obj: Any) -> None:
        """Accept once while retaining draft/conflict and callback failures."""
        if self._accepting or self._callback_attempted:
            return
        self._accepting = True
        parent = self.uistate.window
        try:
            self._accept_name()
        except Exception as error:
            LOG.exception("Could not accept Name grouping")
            if self._callback_attempted:
                detail = (
                    _(
                        "Name acceptance or its window cleanup did not finish. "
                        "The owner's draft may have changed; inspect it before saving. "
                        "Acceptance will not be repeated. %s"
                    )
                    % error
                )
                if getattr(self, "opened", False):
                    self.top.get_object("button118").set_sensitive(False)
                    self.grouping_message.set_text(detail)
                else:
                    ErrorDialog(
                        _("Name acceptance did not finish"), detail, parent=parent
                    )
            else:
                self.grouping_message.set_text(str(error))
        finally:
            self._accepting = False

    def save(self, *obj: Any) -> None:
        """Retain the native Name acceptance entry point."""
        self.cb_save(*obj)

    def _accept_name(self) -> None:
        """Save the name setting. All is ok, except grouping. We need to
        consider:
         1/     global set, not local set --> unset (ask if global unset)
         2/     global set,     local set --> unset (only local unset!)
         3/ not global set,     local set
         or not global set, not local set --> unset
         4/ not local set, not global set
         or not local set,     global set --> set val (ask global or local)
         5/     local set, not global set --> set (change local)
         6/     local set,     global set --> set (set to global if possible)
        """
        self._require_grouping_owner()
        if self.surntab.curr_celle is not None:
            self.surntab.curr_celle.editing_done()
        self.cb_surname_changed()
        surname = self.obj.get_primary_surname().get_surname()
        self._get_global_grouping(surname)
        expected_object = self.obj
        expected_name = deepcopy(self.obj.serialize())
        expected_mapping = self._global_mapping_baseline
        candidate: Name = deepcopy(self.obj)
        ngm: Literal[False] | str | None = False
        closeit = True
        group_as = self.obj.get_group_as()
        grouping_active = self.group_over.get_active()

        if not grouping_active:
            # user wants to group with surname
            if self.global_group_set and not self.original_group_set:
                # warn that group will revert to surname
                from ..dialog import QuestionDialog2

                q = QuestionDialog2(
                    _("Break global name grouping?"),
                    _(
                        "All people with the name of %(surname)s will no longer "
                        "be grouped with the name of %(group_name)s."
                    )
                    % {
                        "surname": html.escape(surname),
                        "group_name": html.escape(self.global_group_as),
                    },
                    _("Continue"),
                    _("Return to Name Editor"),
                    parent=self.window,
                )
                val = q.run()
                if val:
                    # delete the grouping link on database
                    ngm = None  # delay setting until dialog closes
                    candidate.set_group_as("")
                else:
                    closeit = False
            elif self.global_group_set and self.original_group_set:
                # we change it only back to surname locally, so store group_as
                # Note: if all surnames are locally changed to surname, we
                #       should actually unsed the global group here ....
                candidate.set_group_as("")
            else:
                # global group not set, don't set local group too:
                candidate.set_group_as("")
        else:
            # user wants to override surname, see what he wants
            if not self.original_group_set:
                # if changed, ask if this has to happen for the entire group,
                # this might be creation of group link, or change of group link
                if self.global_group_as != group_as:
                    from ..dialog import QuestionDialog2

                    q = QuestionDialog2(
                        _("Group all people with the same name?"),
                        _(
                            "You have the choice of grouping all people with the "
                            "name of %(surname)s with the name of %(group_name)s, or "
                            "just mapping this particular name."
                        )
                        % {
                            "surname": html.escape(surname),
                            "group_name": html.escape(group_as),
                        },
                        _("Group all"),
                        _("Group this name only"),
                        parent=self.window,
                    )
                    val = q.run()
                    if val:
                        if group_as == surname:
                            ngm = None  # delay setting until dialog closes
                        else:
                            ngm = group_as  # delay setting until dialog closes
                        candidate.set_group_as("")
                    else:
                        if self.global_group_set:
                            # allow smith to Dummy, but one person still Smith
                            candidate.set_group_as(group_as)
                        elif group_as == surname:
                            candidate.set_group_as("")
                        else:
                            candidate.set_group_as(group_as)
                else:
                    # keep original value, no original group
                    candidate.set_group_as("")
            elif not self.global_group_set:
                # don't ask user, group was set locally before,
                # change it locally only
                if group_as == surname:
                    # remove grouping
                    candidate.set_group_as("")
                else:
                    pass

            else:
                # locally set group and global group set
                if group_as == self.global_group_as:
                    # unset local group, go with global one
                    candidate.set_group_as("")
                else:
                    # local set is different from global, keep it like that
                    pass

        if closeit:
            self._require_grouping_owner()
            if (
                self.obj is not expected_object
                or self.obj.serialize() != expected_name
                or self.group_over.get_active() != grouping_active
                or self.db.get_name_group_mapping(surname) != expected_mapping
            ):
                raise RuntimeError(
                    _(
                        "The Name draft or global grouping changed while "
                        "you decided. Choose OK to review the current values."
                    )
                )
            db, state, path = self.db, self.dbstate, self._origin_path
            parent = self.uistate.window
            self._callback_attempted = True
            self.obj.unserialize(candidate.serialize())
            if self.callback:
                self.callback(self.obj)
            self.callback = None
            self._name_accepted = True
            self.close()
            # bug 12328 to avoid gui interaction during view rebuild, delay
            # the rebuild until closeing this dialog
            if ngm is not False:
                try:
                    if (
                        state.db is not db
                        or not db.is_open()
                        or db.readonly
                        or db.get_save_path() != path
                        or getattr(db, "transaction", None) is not None
                        or db.get_name_group_mapping(surname) != expected_mapping
                    ):
                        raise RuntimeError(
                            _(
                                "The original tree or saved grouping changed "
                                "before the shared grouping could be applied."
                            )
                        )
                    db.set_name_group_mapping(surname, ngm)
                except Exception as error:
                    LOG.exception(
                        "Shared grouping did not finish after Name acceptance"
                    )
                    ErrorDialog(
                        _("Shared Name grouping did not finish"),
                        _(
                            "The Name was sent to its owner's draft. Shared grouping "
                            "completion is unconfirmed and may already have been saved. "
                            "Inspect that owner's Name and the original tree's grouping "
                            "before another change. The Name callback was not repeated.\n%s"
                        )
                        % error,
                        parent=parent,
                    )

    def close(self, *obj: Any) -> None:
        """Restore the original Name on every unaccepted close before cleanup."""
        if self.obj is None:
            return
        if not self._name_accepted:
            self.restore_original()
        close_args = obj if not self._name_accepted else ()
        EditSecondary.close(self, *close_args)

    def _cleanup_on_exit(self) -> None:
        """Release grouping callbacks without altering a restored or accepted Name."""
        self._grouping_ready = False
        self.surntab.on_change = None
        self._origin_db = None
        EditSecondary._cleanup_on_exit(self)
