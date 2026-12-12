#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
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
import sys
import html
import logging
import os
import unicodedata
from collections.abc import Callable
from typing import Any

_LOG = logging.getLogger(".dialog")

# -------------------------------------------------------------------------
#
# GNOME/GTK+ modules
#
# -------------------------------------------------------------------------
from gi.repository import GObject
from gi.repository import Gtk
from gi.repository import Gdk
from gi.repository import GdkPixbuf
from gi.repository import Pango

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.const import ICON as ICON_PATH, URL_BUGHOME
from gramps.gen.config import config
from gramps.gen.constfunc import is_quartz
from .glade import Glade, require_toplevel
from .display import display_url

try:
    ICON = GdkPixbuf.Pixbuf.new_from_file(ICON_PATH)
except:
    ICON = None


def choose_destination(
    parent: Gtk.Window | None, title: str, current: str, directory: bool
) -> str | None:
    """Propose an existing parent without changing the target on cancellation."""
    action = (
        Gtk.FileChooserAction.SELECT_FOLDER if directory else Gtk.FileChooserAction.SAVE
    )
    dialog = Gtk.FileChooserDialog(title=title, transient_for=parent, action=action)
    try:
        dialog.add_buttons(
            _("_Cancel"),
            Gtk.ResponseType.CANCEL,
            _("_Select") if directory else _("_Save"),
            Gtk.ResponseType.OK,
        )
        if current:
            try:
                folder = os.path.abspath(current)
                if not directory:
                    folder, filename = os.path.split(folder)
                    if filename:
                        dialog.set_current_name(filename)
                while not os.path.isdir(folder):
                    parent_folder = os.path.dirname(folder)
                    if parent_folder == folder:
                        break
                    folder = parent_folder
                else:
                    dialog.set_current_folder(folder)
            except (OSError, ValueError):
                _LOG.debug("Unable to initialise the report destination folder.")
        if dialog.run() == Gtk.ResponseType.OK:
            return dialog.get_filename() or None
        return None
    finally:
        dialog.destroy()


class SaveDialog:
    def __init__(self, msg1, msg2, task1, task2, parent=None):
        self.xml = Glade(toplevel="savedialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        self.dontask = self.xml.get_object("dontask")
        self.task1 = task1
        self.task2 = task2

        label1 = self.xml.get_object("sd_label1")
        label1.set_text('<span weight="bold" size="larger">%s</span>' % msg1)
        label1.set_use_markup(True)

        label2 = self.xml.get_object("sd_label2")
        label2.set_text(msg2)
        label2.set_use_markup(True)
        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.top.show()
        response = self.top.run()
        if response == Gtk.ResponseType.NO:
            self.task1()
        elif response == Gtk.ResponseType.YES:
            self.task2()

        config.set("interface.dont-ask", self.dontask.get_active())
        self.top.destroy()
        if parent and parent_modal:
            parent.set_modal(True)


def _prepare_confirmation(builder: Glade, default: str) -> None:
    """Keep the decision, consequences and safe keyboard choice together."""
    dialog = require_toplevel(builder)
    heading = builder.get_object("qd_label1")
    details = builder.get_object("qd_label2")
    dialog.get_accessible().set_name(heading.get_text())
    dialog.get_accessible().set_description(details.get_text())
    dialog.set_default_size(440, -1)
    for label in (heading, details):
        label.set_line_wrap(True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(54)
        label.set_xalign(0)
        label.set_selectable(True)
    body = builder.get_object("box1")
    parent = body.get_parent()
    parent.remove(body)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_min_content_height(78)
    scroll.set_max_content_height(180)
    scroll.set_propagate_natural_height(True)
    scroll.set_propagate_natural_width(True)
    scroll.add(body)
    parent.pack_start(scroll, True, True, 0)
    scroll.show_all()
    actions = builder.get_object("hbuttonbox1")
    for button in actions.get_children():
        button.set_size_request(44, 44)
        button.set_receives_default(True)
        caption = button.get_child()
        if isinstance(caption, Gtk.Label):
            caption.set_line_wrap(True)
            caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            caption.set_max_width_chars(28)
    actions.set_layout(Gtk.ButtonBoxStyle.EXPAND)
    if actions.get_preferred_width()[1] > 260:
        actions.set_orientation(Gtk.Orientation.VERTICAL)
    choice = builder.get_object(default)
    choice.grab_default()
    choice.grab_focus()


class QuestionDialog:
    def __init__(
        self,
        msg1: str,
        msg2: str,
        label: str,
        task: Callable[[], object],
        parent: Gtk.Window | None = None,
    ) -> None:
        """Invoke the supplied action only after an explicit acceptance."""
        self.xml = Glade(toplevel="questiondialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        label1 = self.xml.get_object("qd_label1")
        label1.set_text(
            '<span weight="bold" size="larger">%s</span>' % html.escape(msg1)
        )
        label1.set_use_markup(True)

        label2 = self.xml.get_object("qd_label2")
        label2.set_text(msg2)
        label2.set_use_markup(True)

        self.xml.get_object("okbutton").set_label(label)
        _prepare_confirmation(self.xml, "no")

        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.top.show()
        response = self.top.run()
        self.top.destroy()
        if parent and parent_modal:
            parent.set_modal(True)
        if response == Gtk.ResponseType.ACCEPT:
            task()


def on_activate_link(label, uri):
    # see aboutdialog.py _show_url()
    display_url(uri)
    return True


class QuestionDialog2:
    def __init__(
        self,
        msg1: str,
        msg2: str,
        label_msg1: str,
        label_msg2: str,
        parent: Gtk.Window | None = None,
    ) -> None:
        """Build an accept-or-decline prompt with a safe initial choice."""
        self.xml = Glade(toplevel="questiondialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        label1 = self.xml.get_object("qd_label1")
        label1.set_text(
            '<span weight="bold" size="larger">%s</span>' % html.escape(msg1)
        )
        label1.set_use_markup(True)

        label2 = self.xml.get_object("qd_label2")
        # see https://github.com/emesene/emesene/issues/723
        label2.connect("activate-link", on_activate_link)
        label2.set_text(msg2)
        label2.set_use_markup(True)

        self.xml.get_object("okbutton").set_label(label_msg1)
        self.xml.get_object("okbutton").set_use_underline(True)
        self.xml.get_object("no").set_label(label_msg2)
        self.xml.get_object("no").set_use_underline(True)

        _prepare_confirmation(self.xml, "no")
        self.parent = parent
        if parent:
            self.top.set_transient_for(parent)
            self.parent_modal = parent.get_modal()
            if self.parent_modal:
                parent.set_modal(False)
        self.top.show()

    def run(self) -> bool:
        """Restore parent modality and return whether the user accepted."""
        response = self.top.run()
        self.top.destroy()
        if self.parent and self.parent_modal:
            self.parent.set_modal(True)
        return bool(response == Gtk.ResponseType.ACCEPT)


class QuestionDialog3:
    """Like QuestionDialog2, but includes cancel button,
    returns: 1  (okbutton, label_msg1)
             0  (no button label_msg2)
             -1 (cancel button)
    """

    def __init__(
        self,
        msg1: str,
        msg2: str,
        label_msg1: str,
        label_msg2: str,
        parent: Gtk.Window | None = None,
    ) -> None:
        """Keep cancellation distinct from both choices."""
        self.xml = Glade(toplevel="questiondialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        label1 = self.xml.get_object("qd_label1")
        label1.set_text(
            '<span weight="bold" size="larger">%s</span>' % html.escape(msg1)
        )
        label1.set_use_markup(True)

        label2 = self.xml.get_object("qd_label2")
        # see https://github.com/emesene/emesene/issues/723
        label2.connect("activate-link", on_activate_link)
        label2.set_text(msg2)
        label2.set_use_markup(True)

        self.xml.get_object("okbutton").set_label(label_msg1)
        self.xml.get_object("okbutton").set_use_underline(True)
        self.xml.get_object("no").set_label(label_msg2)
        self.xml.get_object("no").set_use_underline(True)
        self.xml.get_object("cancelbutton").show()
        _prepare_confirmation(self.xml, "cancelbutton")

        self.parent = parent
        if parent:
            self.top.set_transient_for(parent)
            self.parent_modal = parent.get_modal()
            if self.parent_modal:
                parent.set_modal(False)
        self.top.show()

    def run(self) -> int:
        """Restore parent modality and return the three-way choice."""
        response = self.top.run()
        self.top.destroy()
        if self.parent and self.parent_modal:
            self.parent.set_modal(True)
        return (
            -1
            if response == Gtk.ResponseType.DELETE_EVENT
            else bool(response == Gtk.ResponseType.ACCEPT)
        )


class OptionDialog:
    def __init__(self, msg1, msg2, btnmsg1, task1, btnmsg2, task2, parent=None):
        self.xml = Glade(toplevel="optiondialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        label1 = self.xml.get_object("od_label1")
        label1.set_text(
            '<span weight="bold" size="larger">%s</span>' % html.escape(msg1)
        )
        label1.set_use_markup(True)

        label2 = self.xml.get_object("od_label2")
        label2.set_text(msg2)
        label2.set_use_markup(True)

        self.xml.get_object("option1").set_label(btnmsg1)
        self.xml.get_object("option2").set_label(btnmsg2)
        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        try:
            self.top.show()
            self.response = self.top.run()
            if self.response == Gtk.ResponseType.NO and task1:
                task1()
            elif self.response == Gtk.ResponseType.YES and task2:
                task2()
        finally:
            self.top.destroy()
            if parent and parent_modal:
                parent.set_modal(True)

    def get_response(self):
        return self.response


class ErrorDialog(Gtk.MessageDialog):
    def __init__(
        self, msg1: object, msg2: str = "", parent: Gtk.Window | None = None
    ) -> None:
        """Show an error with a plain-text explanation."""
        Gtk.MessageDialog.__init__(
            self, transient_for=parent, modal=True, message_type=Gtk.MessageType.ERROR
        )
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.set_markup('<span weight="bold" size="larger">%s</span>' % str(msg1))
        self.format_secondary_text(msg2)
        self.set_icon(ICON)
        self.set_title("%s - Gramps" % str(msg1))
        if parent:
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.show()
        self.run()
        self.destroy()
        if parent and parent_modal:
            parent.set_modal(True)


class RunDatabaseRepair(ErrorDialog):
    def __init__(self, msg: str, parent: Gtk.Window | None = None) -> None:
        """Explain when the database repair tool may help."""
        ErrorDialog.__init__(
            # These exact strings are also in cli/user.py -- keep them in sync
            self,
            _("Error detected in database"),
            _(
                "Gramps has detected an error in the database. This can "
                'usually be resolved by running the "Check and Repair Database" '
                "tool.\n\nIf this problem continues to exist after running this "
                "tool, please file a bug report at "
                "%(gramps_bugtracker_url)s\n\n"
            )
            % {"gramps_bugtracker_url": URL_BUGHOME}
            + msg,
            parent,
        )


class DBErrorDialog(ErrorDialog):
    def __init__(self, msg: str, parent: Gtk.Window | None = None) -> None:
        """Report a storage failure without initiating a repair."""
        ErrorDialog.__init__(
            # These exact strings are also in cli/user.py -- keep them in sync
            self,
            _("Low level database corruption detected"),
            _(
                "Gramps has detected a problem in the underlying "
                "database. This can sometimes be repaired from "
                "the Family Tree Manager. Select the database and "
                "click on the Repair button"
            )
            + "\n\n"
            + msg,
            parent,
        )


class WarningDialog(Gtk.MessageDialog):
    def __init__(
        self, msg1: str, msg2: str = "", parent: Gtk.Window | None = None
    ) -> None:
        """Show the warning and restore the parent window."""
        Gtk.MessageDialog.__init__(
            self, transient_for=parent, modal=True, message_type=Gtk.MessageType.WARNING
        )
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.set_markup('<span weight="bold" size="larger">%s</span>' % msg1)
        self.format_secondary_markup(msg2)
        # FIXME: Hyper-links in the secondary text display as underlined text,
        # but clicking on the link fails with
        # GtkWarning: Unable to show 'https://www.gramps-project.org/wiki/index.php?title=How_to_make_a_backup': Operation not supported
        # self.connect('activate-link'... fails with
        # <WarningDialog object at 0x4880300 (GtkMessageDialog at 0x5686010)>: unknown signal name: activate-link
        self.set_icon(ICON)
        self.set_title("%s - Gramps" % msg1)
        if parent:
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.show()
        self.run()
        self.destroy()
        if parent and parent_modal:
            parent.set_modal(True)


class OkDialog(Gtk.MessageDialog):
    def __init__(self, msg1, msg2="", parent=None):
        Gtk.MessageDialog.__init__(
            self, transient_for=parent, modal=True, message_type=Gtk.MessageType.INFO
        )
        self.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        self.set_markup('<span weight="bold" size="larger">%s</span>' % msg1)
        self.format_secondary_text(msg2)
        self.set_icon(ICON)
        self.set_title("%s - Gramps" % msg1)
        if parent:
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.show()
        self.run()
        self.destroy()
        if parent and parent_modal:
            parent.set_modal(True)


class InfoDialog:
    """
    Non modal dialog to show selectable info in a scrolled window
    """

    def __init__(
        self,
        msg1: str,
        infotext: str | list[Any],
        parent: Gtk.Window | None = None,
        monospaced: bool = False,
    ) -> None:
        """Display selectable information with optional structured rows."""
        self.xml = Glade(toplevel="infodialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        label = self.xml.get_object("toplabel")
        label.set_text('<span weight="bold" size="larger">%s</span>' % msg1)
        label.set_use_markup(True)

        infoview = self.xml.get_object("infoview")
        infobuffer = Gtk.TextBuffer()
        infoview.set_buffer(infobuffer)

        if isinstance(infotext, str):
            infobuffer.set_text(infotext)
        else:
            for item in infotext:
                enditer = infobuffer.get_end_iter()
                if isinstance(item, str):
                    infobuffer.insert(enditer, item + "\n")
                elif isinstance(item, list):
                    grid = Gtk.Grid()
                    grid.set_margin_start(6)
                    grid.set_margin_end(6)
                    grid.set_column_spacing(12)
                    if unicodedata.bidirectional(item[0][0][0]) == "R":
                        grid.set_direction(Gtk.TextDirection.RTL)
                    for offset_y, row in enumerate(item):
                        for offset_x, col in enumerate(row):
                            cell = Gtk.Label(col)
                            cell.set_halign(Gtk.Align.END)
                            grid.attach(cell, offset_x, offset_y, 1, 1)
                    grid.show_all()
                    anchor = infobuffer.create_child_anchor(enditer)
                    infoview.add_child_at_anchor(grid, anchor)
                    enditer = infobuffer.get_end_iter()
                    infobuffer.insert(enditer, "\n")

        if monospaced:
            startiter, enditer = infobuffer.get_bounds()
            tag = infobuffer.create_tag(family="Monospace")
            infobuffer.apply_tag(tag, startiter, enditer)

        if parent:
            self.top.set_transient_for(parent)
        self.top.connect("response", self.destroy)
        self.top.show()

    def destroy(self, dialog, response_id):
        # no matter how it finishes, destroy dialog
        dialog.destroy()


class MissingMediaDialog:
    def __init__(
        self,
        msg1: str,
        msg2: str,
        task1: Callable[[], None],
        task2: Callable[[], None],
        task3: Callable[[], None],
        parent: Gtk.Window | None = None,
    ) -> None:
        """Resolve missing media and restore modal ownership on every exit."""
        self.xml = Glade(toplevel="missmediadialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % msg1)

        self.task1 = task1
        self.task2 = task2
        self.task3 = task3

        label1 = self.xml.get_object("label4")
        label1.set_text('<span weight="bold" size="larger">%s</span>' % msg1)
        label1.set_use_markup(True)

        label2 = self.xml.get_object("label3")
        label2.set_text(msg2)
        label2.set_use_markup(True)

        check_button = self.xml.get_object("use_always")

        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        try:
            self.top.show()
            self.top.connect("delete_event", self.warn)
            response = Gtk.ResponseType.DELETE_EVENT
            # Keep the native decision mandatory when the X button is used.
            while response == Gtk.ResponseType.DELETE_EVENT:
                response = self.top.run()
            if response == 1:
                self.task1()
            elif response == 2:
                self.task2()
            elif response == 3:
                self.task3()
            if check_button.get_active():
                self.default_action = response
            else:
                self.default_action = 0
        finally:
            try:
                self.top.destroy()
            finally:
                if parent and parent_modal:
                    parent.set_modal(True)

    def warn(self, obj, obj2):
        WarningDialog(
            _("Attempt to force closing the dialog"),
            _(
                "Please do not force closing this important dialog.\n"
                "Instead select one of the available options"
            ),
            parent=self.top,
        )
        return True


class MultiSelectDialog:
    """
    Allows a Yes, No, Cancel dialog that includes a checkbox
    with "Use this answer for the rest of the items" that works with 'Yes'
    """

    def __init__(
        self,
        msg1_func,
        msg2_func,
        items,
        lookup,
        cancel_func=None,
        no_func=None,
        yes_func=None,
        multi_yes_func=None,
        parent=None,
    ):
        """
        msg1_func a function to display big bold text at top
        msg2_func a function to display normal text at center of dialog
        items   a list of objects (often handles) passed to lookup
                Must be a list, not a generator
        lookup  A function that looks up an object to pass to yes/no/multi_func
        cancel_func     A function or None called on cancel.
        yes_func        A function or None called on Yes.
        no_func         A function or None called on No.
        multi_yes_func  A function or None called on Yes with
                        "use this answer for rest" checked.
        The above xxx_func calls will have parameters:
            object from lookup function
            "parent=" set to this dialog for transient parent purposes.
        """
        self.xml = Glade(toplevel="multiselectdialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)

        self.msg1_func = msg1_func
        self.msg2_func = msg2_func
        self.items = items
        self.lookup = lookup
        self.cancel_func = cancel_func
        self.no_func = no_func
        self.yes_func = yes_func

        label1 = self.xml.get_object("label6")
        label2 = self.xml.get_object("label5")
        check_button = self.xml.get_object("apply_to_rest")
        cancel_button = self.xml.get_object("button183")

        parent_modal = False
        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.top.connect("key-press-event", self.cb_key_press)

        default_action = 0
        try:
            for indx, selected in enumerate(items):
                item = self.lookup(selected)
                if default_action == 0:
                    msg1 = self.msg1_func(item)
                    msg2 = self.msg2_func(item)

                    self.top.set_title("%s - Gramps" % msg1)
                    label1.set_text(
                        '<span weight="bold" size="larger">%s</span>'
                        % html.escape(msg1)
                    )
                    label1.set_use_markup(True)
                    label2.set_text(msg2)
                    label2.set_use_markup(True)
                    self.top.set_default_response(1)
                    cancel_button.grab_focus()
                    self.top.show()
                    response = self.top.run()
                    if response == Gtk.ResponseType.DELETE_EVENT:
                        response = 1

                    if check_button.get_active():
                        # Run the multiple yes if the remainder is explicitly accepted.
                        if multi_yes_func and response == 3:
                            multi_yes_func(items[indx:], parent=self.top)
                            break
                        default_action = response
                else:
                    response = default_action
                # Now do it
                if response == 1:  # Cancel
                    if self.cancel_func:
                        self.cancel_func(item, parent=self.top)
                    break
                elif response == 2:  # No
                    if self.no_func:
                        self.no_func(item, parent=self.top)
                elif response == 3:  # Yes
                    if self.yes_func:
                        self.yes_func(item, parent=self.top)
        finally:
            self.top.destroy()
            if parent and parent_modal:
                parent.set_modal(True)

    def cb_key_press(self, _obj, event):
        """Map Escape to the existing Cancel response."""
        if event.keyval == Gdk.KEY_Escape:
            self.top.response(1)
            return True
        return False


class MessageHideDialog:
    def __init__(self, title, message, key, parent=None):
        self.xml = Glade(toplevel="hidedialog")

        self.top = require_toplevel(self.xml)
        self.top.set_icon(ICON)
        self.top.set_title("%s - Gramps" % title)

        dont_show = self.xml.get_object("dont_show")
        dont_show.set_active(config.get(key))
        title_label = self.xml.get_object("title")
        title_label.set_text('<span size="larger" weight="bold">%s</span>' % title)
        title_label.set_use_markup(True)

        self.xml.get_object("message").set_text(message)

        dont_show.connect("toggled", self.update_checkbox, key)
        if parent:
            self.top.set_transient_for(parent)
            parent_modal = parent.get_modal()
            if parent_modal:
                parent.set_modal(False)
        self.top.run()
        self.top.destroy()
        if parent and parent_modal:
            parent.set_modal(True)

    def update_checkbox(self, obj, constant):
        config.set(constant, obj.get_active())
        config.save()


## Testing function of some of these dialogs
def main(args):
    win = Gtk.Window()
    win.set_title("Dialog test window")
    win.set_position(Gtk.WindowPosition.CENTER)
    # Set the mnemonic modifier on Macs to alt-ctrl so that it
    # doesn't interfere with the extended keyboard, see
    # https://gramps-project.org/bugs/view.php?id=6943
    if is_quartz():
        win.set_mnemonic_modifier(
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK
        )

    def cb(window, event):
        Gtk.main_quit()

    win.connect("delete-event", cb)

    def test_info(obj):
        InfoDialog("The title", "This is a lot of info\n to show to all!", parent=win)

    vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    win.add(vbox)

    btn1 = Gtk.Button("Info dialog")
    btn1.connect("clicked", test_info)
    vbox.pack_start(btn1, True, True, 0)

    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    import sys

    # fall back to root logger for testing
    _LOG = logging.getLogger()
    sys.exit(main(sys.argv))
