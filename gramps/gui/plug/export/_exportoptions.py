#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2008 Donald N. Allingham
# Copyright (C) 2008      Gary Burton
# Copyright (C) 2008      Robert Cheramy <robert@cheramy.net>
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

"""Provide the common export options for Exporters."""

# -------------------------------------------------------------------------
#
# python modules
#
# -------------------------------------------------------------------------
from typing import TYPE_CHECKING, Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import COLON, GRAMPS_LOCALE as glocale

if TYPE_CHECKING:
    from gi.repository import Gtk

    from gramps.gen.db.base import DbReadBase
    from gramps.gen.dbstate import DbState
    from gramps.gen.filters import FilterList
    from gramps.gen.lib import Person
    from gramps.gui.displaystate import DisplayState

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext  # else "nearby" comments are ignored
from gramps.gen.config import ConfigManager, config
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.filters import GenericFilter, rules
from ...utils import ProgressMeter
from ...user import User
from gramps.gen.proxy.filter import FilterProxyDb
from gramps.gen.proxy.living import LivingProxyDb
from gramps.gen.proxy.private import PrivateProxyDb
from gramps.gen.proxy.referencedbyselection import ReferencedBySelectionProxyDb

# -------------------------------------------------------------------------
#
# Attempt to load the GZIP library. Some version of python do not seem
# to be compiled with this available.
#
# -------------------------------------------------------------------------
try:
    import gzip

    _gzip_ok = 1
except ImportError:
    _gzip_ok = 0


class Progress:
    """
    Mirros the same interface that the ExportAssistant uses in the
    selection, but this is for the preview selection.
    """

    def __init__(self, parent: "Gtk.Window | None") -> None:
        """Start the progress meter for a filter preview."""
        from gi.repository import Gtk

        self.pm = ProgressMeter(
            _("Selecting Preview Data"), _("Selecting..."), parent=parent
        )
        self.progress_cnt = 0
        self.title = _("Selecting...")
        while Gtk.events_pending():
            Gtk.main_iteration()

    def reset(self, title: str) -> None:
        """Describe the next filter."""
        from gi.repository import Gtk

        self.pm.set_header(title)
        self.title = title
        while Gtk.events_pending():
            Gtk.main_iteration()

    def set_total(self, count: int) -> None:
        """Include one final step when the preview closes."""
        from gi.repository import Gtk

        self.pm.set_pass(self.title, total=count + 1)
        while Gtk.events_pending():
            Gtk.main_iteration()

    def update(self, count: int) -> None:
        """Advance one filter and let GTK repaint."""
        from gi.repository import Gtk

        self.pm.step()
        while Gtk.events_pending():
            Gtk.main_iteration()

    def close(self) -> None:
        """Finish the meter even when selection stopped early."""
        self.pm.step()
        self.pm.close()


# -------------------------------------------------------------------------
#
# WriterOptionBox
#
# -------------------------------------------------------------------------
ReviewState = tuple[tuple[tuple[str, str], ...], tuple[int, ...]]


class WriterOptionBox:
    """
    Create a VBox with the option widgets and define methods to retrieve
    the options.

    """

    exchange: bool = False

    def prepare_exchange(self) -> None:
        """Use a disposable selection and privacy policy for service transfers."""
        settings = ConfigManager("")
        settings.register(
            "export.proxy-order",
            [
                ["privacy", 1],
                ["living", 3],
                ["person", 0],
                ["note", 0],
                ["reference", 1],
            ],
        )
        self.set_config(settings)
        self.exchange_database = self.dbstate.db
        self.exchange_revision = getattr(self.exchange_database, "has_changed", None)
        self.exchange = True

    def require_exchange_current(self) -> None:
        """Do not publish after a tree switch or a change during progress callbacks."""
        if self.exchange and (
            self.dbstate.db is not self.exchange_database
            or not self.exchange_database.is_open()
            or self.exchange_revision is None
            or self.exchange_revision
            != getattr(self.exchange_database, "has_changed", None)
        ):
            raise OSError(_("The family tree changed. Review a new service copy."))

    def __init__(
        self,
        person: "Person | None",
        dbstate: "DbState",
        uistate: "DisplayState",
        track: list[int] | None = None,
        window: "Gtk.Window | None" = None,
    ) -> None:
        """Keep preview state and window ownership local to this export."""
        self.person = person
        self.dbstate = dbstate
        self.uistate = uistate
        self.track = [] if track is None else track
        self.window = window
        self.preview_dbase: DbReadBase | None = None
        self._preview_source: DbReadBase | None = None
        self._preview_revision: int | None = None
        self._preview_scope: ReviewState | None = None
        self.preview_button: Gtk.Button | None = None
        self.preview_proxy_button: dict[str, Gtk.Button] = {}
        self.proxy_options_showing = False
        self.spacer_up: Gtk.Button
        self.spacer_down: Gtk.Button
        self.proxy_dbase: dict[str, DbReadBase] = {}
        self.private = 0
        self.restrict_num = 0
        self.reference_num = 0
        self.cfilter = None
        self.nfilter = None
        self.restrict_option: Gtk.ComboBox | None = None
        self.private_check: Gtk.CheckButton | None = None
        self.filter_obj: Gtk.ComboBox | None = None
        self.filter_note: Gtk.ComboBox | None = None
        self.reference_filter: Gtk.ComboBox | None = None
        self.initialized_show_options = False
        self.set_config(config)
        # The following are special properties. Create them to force the
        # export wizard to not ask for a file, and to override the
        # confirmation message:
        # self.no_fileselect = True
        # self.confirm_text = "You made it, kid!"

    def set_config(self, config: ConfigManager) -> None:
        """
        Set the config used for these proxies. Allows WriterOptionBox
        to be used by reports, etc. The default is to use Gramps's
        system config.
        """
        self.config = config

    def _clear_preview(self) -> None:
        """Retire all calculated counts and links without applying preferences."""
        self.preview_dbase = None
        self._preview_source = None
        self._preview_revision = None
        self._preview_scope = None
        self.proxy_dbase.clear()
        if self.preview_button:
            self.preview_button.set_sensitive(True)
        for proxy_name, button in self.preview_proxy_button.items():
            if proxy_name != "unfiltered":
                button.set_sensitive(False)
                button.set_label(_("Not calculated"))

    def mark_dirty(self, widget: object | None = None) -> None:
        """Retire previews before reading a different selection."""
        self._clear_preview()
        self.parse_options()

    def get_option_box(self) -> "Gtk.Box":
        """Build up a Gtk.Box that contains the standard options."""
        from gi.repository import Gtk
        from gi.repository import Pango

        widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if config.get("interface.modern-workspace"):
            widget.get_style_context().add_class("gramps-export-options")
            widget.set_border_width(20)
            widget.set_spacing(12)

        full_database_row = Gtk.Box()
        label = Gtk.Label(label=_("Unfiltered Family Tree:"))
        full_database_row.pack_start(label, True, True, 0)
        people_count = len(self.dbstate.db.get_person_handles())
        # Translators: leave all/any {...} untranslated
        button = Gtk.Button(
            label=ngettext(
                "{number_of} Person", "{number_of} People", people_count
            ).format(number_of=people_count)
        )
        button.set_tooltip_text(_("Click to see preview of unfiltered data"))
        button.set_size_request(107, -1)
        button.connect("clicked", self.show_preview_data, "unfiltered")
        self.preview_proxy_button["unfiltered"] = button
        self.spacer = Gtk.Box()
        full_database_row.pack_end(self.spacer, False, True, 0)
        full_database_row.pack_end(button, False, True, 0)

        widget.pack_start(full_database_row, False, True, 0)

        self.private_check = Gtk.CheckButton.new_with_mnemonic(
            _("_Do not include records marked private")
        )
        self.private_check.connect("clicked", self.mark_dirty)
        self.private_check.set_active(bool(self.get_proxy_value("privacy")))

        self.proxy_widget: dict[str, Gtk.Box] = {}
        self.vbox_n: list[Gtk.Box] = []
        self.up_n: list[Gtk.Button] = []
        self.down_n: list[Gtk.Button] = []
        row = 0
        for proxy_name in self.get_proxy_names():
            frame = self.build_frame(proxy_name, row)
            widget.pack_start(frame, False, True, 0)
            row += 1

        hbox = Gtk.Box()
        self.advanced_button = Gtk.Button(label=_("Change order"))
        self.advanced_button.set_size_request(150, -1)
        self.proxy_options_showing = False
        self.advanced_button.connect("clicked", self.show_options)
        hbox.pack_end(self.advanced_button, False, True, 0)
        self.preview_button = Gtk.Button(label=_("Calculate Previews"))
        self.preview_button.connect("clicked", self.preview)
        hbox.pack_end(self.preview_button, False, True, 0)
        widget.pack_start(hbox, False, True, 0)

        for name, combo in (
            ("person", self.filter_obj),
            ("living", self.restrict_option),
            ("reference", self.reference_filter),
            ("note", self.filter_note),
        ):
            if combo is None:
                raise ValueError(_("The export filter configuration is incomplete."))
            cell = Gtk.CellRendererText()
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            combo.pack_start(cell, True)
            combo.add_attribute(cell, "text", 0)
            combo.set_model(self.build_model(name))
            combo.set_active(self.get_proxy_value(name))
            combo.connect("changed", self.mark_dirty)
        if self.exchange:
            notice = Gtk.Label(
                label=_(
                    "Service copy: exclude private records, people assessed as living and unlinked records. The researcher header is omitted. Check names, notes, citations and media links for sensitive information. For a complete backup use the ordinary Export command."
                ),
                xalign=0,
            )
            notice.set_line_wrap(True)
            notice.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            notice.set_max_width_chars(52)
            widget.pack_start(notice, False, False, 0)
            widget.reorder_child(notice, 0)
            for control in (
                self.private_check,
                self.restrict_option,
                self.reference_filter,
                self.advanced_button,
            ):
                if control is not None:
                    control.set_sensitive(False)
        return widget

    def _preview_current(self) -> bool:
        """Reject previously calculated rows after edits or a tree switch."""
        return (
            self._preview_source is not None
            and self._preview_source is self.dbstate.db
            and self._preview_source.is_open()
            and self._preview_revision is not None
            and self._preview_revision
            == getattr(self._preview_source, "has_changed", None)
            and self._preview_scope == self.get_review_state()
        )

    def show_preview_data(
        self, widget: "Gtk.Button", proxy_name: str | None = None
    ) -> None:
        """Show the current tree or a still-current stage of its preview."""
        from gramps.gen.dbstate import DbState
        from ..quick import run_quick_report_by_name

        if proxy_name is None:
            proxy_name = getattr(widget, "proxy_name", "")
        if proxy_name == "unfiltered":
            dbstate = self.dbstate
        else:
            if (
                not self._preview_current()
                or not proxy_name
                or proxy_name not in self.proxy_dbase
            ):
                self._clear_preview()
                return
            dbstate = DbState()
            dbstate.db = self.proxy_dbase[proxy_name]
            dbstate.open = True
        run_quick_report_by_name(
            dbstate, self.uistate, "filterbyname", "all", track=self.track
        )

    def preview(self, widget: object) -> None:
        """Display calculated filters only if the source stayed current throughout."""
        self._clear_preview()
        self.parse_options()
        source = self.dbstate.db
        self._preview_source = source
        self._preview_revision = getattr(source, "has_changed", None)
        self._preview_scope = self.get_review_state()
        progress = Progress(self.window)
        try:
            self.preview_dbase = self.get_filtered_database(
                source, progress, preview=True
            )
        finally:
            progress.close()
            if self.preview_dbase is None or not self._preview_current():
                self._clear_preview()
            elif self.preview_button:
                self.preview_button.set_sensitive(False)

    def build_frame(self, proxy_name: str, row: int) -> "Gtk.Frame":
        """
        Build a frame for a proxy option. proxy_name is a string.
        """
        # Make a box and put the option in it:
        from gi.repository import Gtk
        from ...widgets import SimpleButton

        # Translators: leave all/any {...} untranslated
        button = Gtk.Button(
            label=ngettext("{number_of} Person", "{number_of} People", 0).format(
                number_of=0
            )
        )
        button.set_size_request(107, -1)
        button.connect("clicked", self.show_preview_data, proxy_name)
        if config.get("interface.modern-workspace"):
            button.set_label(_("Not calculated"))
            box_label = _("Preview after this filter")
            button.get_accessible().set_name(box_label)
        if proxy_name == "person":
            # Frame Person:
            self.filter_obj = Gtk.ComboBox()
            label = Gtk.Label(label=_("_Person Filter") + COLON)
            label.set_halign(Gtk.Align.START)
            label.set_size_request(120, -1)
            label.set_margin_start(5)
            label.set_margin_end(5)
            label.set_use_underline(True)
            label.set_mnemonic_widget(self.filter_obj)
            box = Gtk.Box()
            box.pack_start(label, False, True, 0)
            box.pack_start(self.filter_obj, True, True, 0)
            box.pack_start(
                SimpleButton(
                    "gtk-edit", lambda obj: self.edit_filter("Person", self.filter_obj)
                ),
                False,
                True,
                0,
            )
            button.set_tooltip_text(_("Click to see preview after person filter"))
        elif proxy_name == "note":
            # Frame Note:
            # Objects for choosing a Note filter:
            self.filter_note = Gtk.ComboBox()
            label_note = Gtk.Label(label=_("_Note Filter") + COLON)
            label_note.set_halign(Gtk.Align.START)
            label_note.set_size_request(120, -1)
            label_note.set_margin_start(5)
            label_note.set_margin_end(5)
            label_note.set_use_underline(True)
            label_note.set_mnemonic_widget(self.filter_note)
            box = Gtk.Box()
            box.pack_start(label_note, False, True, 0)
            box.pack_start(self.filter_note, True, True, 0)
            box.pack_start(
                SimpleButton(
                    "gtk-edit", lambda obj: self.edit_filter("Note", self.filter_note)
                ),
                False,
                True,
                0,
            )
            button.set_tooltip_text(_("Click to see preview after note filter"))
        elif proxy_name == "privacy":
            # Frame 3:
            label = Gtk.Label(label=_("Privacy Filter") + COLON)
            label.set_halign(Gtk.Align.START)
            label.set_size_request(120, -1)
            label.set_margin_start(5)
            label.set_margin_end(5)
            box = Gtk.Box()
            box.pack_start(label, False, True, 0)
            if self.private_check is None:
                raise ValueError(_("The privacy control is unavailable."))
            box.add(self.private_check)
            button.set_tooltip_text(_("Click to see preview after privacy filter"))
        elif proxy_name == "living":
            # Frame 4:
            label = Gtk.Label(label=_("Living Filter") + COLON)
            label.set_halign(Gtk.Align.START)
            label.set_size_request(120, -1)
            label.set_margin_start(5)
            label.set_margin_end(5)
            box = Gtk.Box()
            box.pack_start(label, False, True, 0)
            self.restrict_option = Gtk.ComboBox()
            box.add(self.restrict_option)
            button.set_tooltip_text(_("Click to see preview after living filter"))
        elif proxy_name == "reference":
            # Frame 5:
            self.reference_filter = Gtk.ComboBox()
            label = Gtk.Label(label=_("Reference Filter") + COLON)
            label.set_halign(Gtk.Align.START)
            label.set_size_request(120, -1)
            label.set_margin_start(5)
            label.set_margin_end(5)
            box = Gtk.Box()
            box.pack_start(label, False, True, 0)
            box.pack_start(self.reference_filter, True, True, 0)
            button.set_tooltip_text(_("Click to see preview after reference filter"))
        else:
            raise AttributeError("Unknown proxy '%s'" % proxy_name)

        frame = Gtk.Frame()
        hbox = Gtk.Box()
        frame.add(hbox)
        vbox = Gtk.Box()
        self.vbox_n.append(vbox)
        up = Gtk.Button()
        up.connect("clicked", self.swap, row - 1)
        up.get_accessible().set_name(_("Move filter up"))
        if row == 0:
            up.set_sensitive(False)
        image = Gtk.Image()
        image.set_from_icon_name("go-up", Gtk.IconSize.MENU)
        up.set_image(image)
        self.up_n.append(up)
        down = Gtk.Button()
        down.connect("clicked", self.swap, row)
        down.get_accessible().set_name(_("Move filter down"))
        image = Gtk.Image()
        image.set_from_icon_name("go-down", Gtk.IconSize.MENU)
        down.set_image(image)
        if row == 4:
            down.set_sensitive(False)
        self.down_n.append(down)
        self.preview_proxy_button[proxy_name] = button
        self.preview_proxy_button[proxy_name].set_sensitive(False)
        box.pack_end(button, False, True, 0)
        if config.get("interface.modern-workspace"):
            box.set_spacing(8)
            box.set_border_width(12)
        hbox.pack_start(box, True, True, 0)
        hbox.pack_end(vbox, False, True, 0)
        self.proxy_widget[proxy_name] = box
        return frame

    def show_options(self, widget: "Gtk.Button | None" = None) -> None:
        """
        Show or hide the option arrows. Needs to add them if first
        time due to the fact that Gramps tends to use show_all rather
        than show.
        """
        from gi.repository import Gtk

        if self.proxy_options_showing:
            self.advanced_button.set_label(_("Change order"))
            self.spacer_up.hide()
            self.spacer_down.hide()
            for n in range(5):
                self.up_n[n].hide()
                self.down_n[n].hide()
        else:
            self.advanced_button.set_label(_("Hide order"))
            if not self.initialized_show_options:
                self.initialized_show_options = True
                # This is necessary because someone used show_all up top
                # Now, we can't add something that we want hidden
                for n in range(5):
                    self.vbox_n[n].pack_start(self.up_n[n], True, True, 0)
                    self.vbox_n[n].pack_end(self.down_n[n], False, True, 0)
                # some spacer buttons:
                up = Gtk.Button()
                up.set_sensitive(False)
                image = Gtk.Image()
                image.set_from_icon_name("go-up", Gtk.IconSize.MENU)
                up.set_image(image)
                self.spacer.pack_start(up, False, True, 0)
                down = Gtk.Button()
                down.set_sensitive(False)
                image = Gtk.Image()
                image.set_from_icon_name("go-down", Gtk.IconSize.MENU)
                down.set_image(image)
                self.spacer.pack_end(down, False, True, 0)
                self.spacer_up = up
                self.spacer_down = down
            self.spacer_up.show()
            self.spacer_down.show()
            for n in range(5):
                self.up_n[n].show()
                self.down_n[n].show()

        self.proxy_options_showing = not self.proxy_options_showing

    def swap(self, widget: "Gtk.Button", row: int | None = None) -> None:
        """
        Swap the order of two proxies.
        """
        from gi.repository import Gtk

        row1 = int(getattr(widget, "row", -1)) if row is None else row
        row2 = row1 + 1
        if self.exchange or row1 < 0 or row2 >= len(self.proxy_widget):
            return
        proxy1 = self.config.get("export.proxy-order")[row1][0]
        proxy2 = self.config.get("export.proxy-order")[row2][0]
        widget1 = self.proxy_widget[proxy1]
        widget2 = self.proxy_widget[proxy2]
        parent1 = widget1.get_parent()
        parent2 = widget2.get_parent()
        if not isinstance(parent1, Gtk.Box) or not isinstance(parent2, Gtk.Box):
            return
        # widget reparent is deprecated from Gtk 3.14. use remove then add.
        parent1.remove(widget1)
        parent2.remove(widget2)
        parent1.add(widget2)
        parent2.add(widget1)
        self.swap_proxy_order(row1, row2)
        self.mark_dirty(widget)

    def __define_person_filters(self) -> list[GenericFilter]:
        """Add person filters if the active person is defined."""

        if self.person is None:
            return []
        name = name_displayer.display(self.person)
        gramps_id = self.person.get_gramps_id()

        des = GenericFilter()
        # feature request 2356: avoid genitive form
        des.set_name(_("Descendants of %s") % name)
        des.add_rule(rules.person.IsDescendantOf([gramps_id, 1]))

        df = GenericFilter()
        # feature request 2356: avoid genitive form
        df.set_name(_("Descendant Families of %s") % name)
        df.add_rule(rules.person.IsDescendantFamilyOf([gramps_id, 1]))

        ans = GenericFilter()
        # feature request 2356: avoid genitive form
        ans.set_name(_("Ancestors of %s") % name)
        ans.add_rule(rules.person.IsAncestorOf([gramps_id, 1]))

        com = GenericFilter()
        com.set_name(_("People with common ancestor with %s") % name)
        com.add_rule(rules.person.HasCommonAncestorWith([gramps_id]))

        return [des, df, ans, com]

    def get_proxy_value(self, proxy_name: str) -> int:
        """Read the selected row or privacy switch."""
        for name, value in self.config.get("export.proxy-order"):
            if name == proxy_name:
                return int(value)
        raise ValueError(_("The export filter configuration is incomplete."))

    def set_proxy_value(self, proxy_name: str, proxy_value: int) -> None:
        """Save a selection to the current export configuration only."""
        [
            name_value
            for name_value in self.config.get("export.proxy-order")
            if name_value[0] == proxy_name
        ][0][1] = int(proxy_value)

    def get_proxy_names(self) -> list[str]:
        """Return the configured processing order."""
        return [name for (name, value) in self.config.get("export.proxy-order")]

    def get_review_state(self) -> ReviewState:
        """Distinguish equal display labels belonging to different filter rows."""
        controls = (
            self.filter_obj,
            self.filter_note,
            self.restrict_option,
            self.reference_filter,
        )
        return tuple(self.get_review_summary()), tuple(
            control.get_active() for control in controls if control is not None
        )

    def get_review_summary(self) -> list[tuple[str, str]]:
        """Describe current controls in processing order without applying them."""
        controls = {
            "person": (_("People"), self.filter_obj),
            "note": (_("Notes"), self.filter_note),
            "living": (_("Living people"), self.restrict_option),
            "reference": (_("Referenced records"), self.reference_filter),
        }
        rows = []
        for name in self.get_proxy_names():
            if name == "privacy":
                if self.private_check is not None:
                    rows.append(
                        (
                            _("Private records"),
                            (
                                _("Excluded")
                                if self.private_check.get_active()
                                else _("Included")
                            ),
                        )
                    )
            elif name in controls:
                title, widget = controls[name]
                if widget is not None:
                    node = widget.get_active_iter()
                    value = (
                        str(widget.get_model()[node][0])
                        if node is not None
                        else _("No selection")
                    )
                    rows.append((title, value))
        if self.exchange:
            rows.append((_("Researcher contact details in header"), _("Excluded")))
        return rows

    def swap_proxy_order(self, row1: int, row2: int) -> None:
        """Exchange the two selected processing stages."""
        po = self.config.get("export.proxy-order")
        po[row1], po[row2] = po[row2], po[row1]

    def parse_options(self) -> None:
        """
        Extract the common values from the GTK widgets.

        After this function is called, the following variables are defined:

           private = privacy requested
           restrict = restrict information on living people
           cfitler = return the GenericFilter selected
           nfilter = return the NoteFilter selected
           reference = restrict referenced/orphaned records

        """
        if self.private_check:
            self.private = self.private_check.get_active()
            self.set_proxy_value("privacy", self.private)

        if self.filter_obj:
            model = self.filter_obj.get_model()
            node = self.filter_obj.get_active_iter()
            if node:
                self.cfilter = model[node][1]
            self.set_proxy_value("person", self.filter_obj.get_active())

        if self.restrict_option:
            model = self.restrict_option.get_model()
            node = self.restrict_option.get_active_iter()
            if node:
                self.restrict_num = model[node][1]
            self.set_proxy_value("living", self.restrict_option.get_active())

        if self.filter_note:
            model = self.filter_note.get_model()
            node = self.filter_note.get_active_iter()
            if node:
                self.nfilter = model[node][1]
            self.set_proxy_value("note", self.filter_note.get_active())

        if self.reference_filter:
            model = self.reference_filter.get_model()
            node = self.reference_filter.get_active_iter()
            if node:
                self.reference_num = model[node][1]
            self.set_proxy_value("reference", self.reference_filter.get_active())

    def get_filtered_database(self, dbase, progress=None, preview=False):
        """
        dbase - the database
        progress - instance that has:
           .reset() method
           .set_total() method
           .update() method
           .progress_cnt integer representing N of total done
        """
        self.require_exchange_current()
        if self.exchange and (
            dbase is not self.exchange_database
            or not dbase.is_open()
            or not self.private
            or self.restrict_num != 3
            or self.reference_num != 1
            or self.get_proxy_names()
            != ["privacy", "living", "person", "note", "reference"]
        ):
            raise OSError(
                _("The service copy requires all privacy filters. Reopen Export.")
            )
        # Increment the progress count for each filter type chosen
        if self.private and progress:
            progress.progress_cnt += 1

        if self.restrict_num > 0 and progress:
            progress.progress_cnt += 1

        if (self.cfilter != None and (not self.cfilter.is_empty())) and progress:
            progress.progress_cnt += 1

        if (self.nfilter != None and (not self.nfilter.is_empty())) and progress:
            progress.progress_cnt += 1

        if self.reference_num > 0 and progress:
            progress.progress_cnt += 1

        if progress:
            progress.set_total(progress.progress_cnt)
            progress.progress_cnt = 0

        if preview:
            self.proxy_dbase.clear()
        for proxy_name in self.get_proxy_names():
            dbase = self.apply_proxy(proxy_name, dbase, progress)
            if preview:
                self.proxy_dbase[proxy_name] = dbase
                self.preview_proxy_button[proxy_name].set_sensitive(True)
                people_count = len(dbase.get_person_handles())
                self.preview_proxy_button[proxy_name].set_label(
                    # Translators: leave all/any {...} untranslated
                    ngettext(
                        "{number_of} Person", "{number_of} People", people_count
                    ).format(number_of=people_count)
                )
        if self.exchange and not preview and not dbase.get_number_of_people():
            raise OSError(_("No people remain after applying the service filters."))
        return dbase

    def apply_proxy(self, proxy_name, dbase, progress=None):
        """
        Apply the named proxy to the dbase, and return.
        proxy_name is one of
           ["person", "note", "privacy", "living", "reference"]
        """
        # If the private flag is set, apply the PrivateProxyDb
        if proxy_name == "privacy":
            if self.private:
                if progress:
                    progress.reset(_("Filtering private data"))
                    progress.update(progress.progress_cnt)
                    progress.progress_cnt += 1
                dbase = PrivateProxyDb(dbase)

        # If the restrict flag is set, apply the LivingProxyDb
        elif proxy_name == "living":
            if self.restrict_num > 0:
                if progress:
                    progress.reset(_("Filtering living persons"))
                    progress.update(progress.progress_cnt)
                    progress.progress_cnt += 1
                mode = [
                    None,  # include living
                    LivingProxyDb.MODE_INCLUDE_LAST_NAME_ONLY,
                    LivingProxyDb.MODE_REPLACE_COMPLETE_NAME,
                    LivingProxyDb.MODE_EXCLUDE_ALL,
                ][self.restrict_num]
                dbase = LivingProxyDb(dbase, mode)  #

        # If the filter returned by cfilter is not empty, apply the
        # FilterProxyDb (Person Filter)
        elif proxy_name == "person":
            if self.cfilter != None and not self.cfilter.is_empty():
                if progress:
                    progress.reset(_("Applying selected person filter"))
                    progress.update(progress.progress_cnt)
                    progress.progress_cnt += 1
                dbase = FilterProxyDb(
                    dbase, self.cfilter, user=User(parent=self.window)
                )

        # Apply the Note Filter
        elif proxy_name == "note":
            if self.nfilter != None and not self.nfilter.is_empty():
                if progress:
                    progress.reset(_("Applying selected note filter"))
                    progress.update(progress.progress_cnt)
                    progress.progress_cnt += 1
                dbase = FilterProxyDb(
                    dbase, note_filter=self.nfilter, user=User(parent=self.window)
                )

        # Apply the ReferencedBySelection
        elif proxy_name == "reference":
            if self.reference_num > 0 and progress:
                progress.reset(_("Filtering referenced records"))
                progress.update(progress.progress_cnt)
                progress.progress_cnt += 1
            if self.reference_num == 0:
                pass
            elif self.reference_num == 1:
                dbase = ReferencedBySelectionProxyDb(dbase, all_people=True)
        else:
            raise AttributeError("no such proxy '%s'" % proxy_name)

        return dbase

    def edit_filter(self, namespace: str, filter_obj: "Gtk.ComboBox | None") -> None:
        """
        Callback which invokes the EditFilter dialog. Will create new
        filter if called if none is selected.
        """
        from ...editors import EditFilter
        from gramps.gen.filters import FilterList, GenericFilterFactory
        from gramps.gen.const import CUSTOM_FILTERS

        if filter_obj is None:
            return
        the_filter = None
        filterdb = FilterList(CUSTOM_FILTERS)
        filterdb.load()
        if filter_obj.get_active() != 0:
            model = filter_obj.get_model()
            node = filter_obj.get_active_iter()
            if node:
                sel_filter = model.get_value(node, 1)
                # the_filter needs to be a particular object for editor
                for filt in filterdb.get_filters(namespace):
                    if filt.get_name() == sel_filter.get_name():
                        the_filter = filt
        else:
            the_filter = GenericFilterFactory(namespace)()
        if the_filter:
            EditFilter(
                namespace,
                self.dbstate,
                self.uistate,
                self.track,
                the_filter,
                filterdb,
                lambda: self.edit_filter_save(filterdb, namespace),
            )
        else:  # can't edit this filter
            from ...dialog import ErrorDialog

            ErrorDialog(
                _("Cannot edit a system filter"),
                _("Please select a different filter to edit"),
                parent=self.window,
            )

    def edit_filter_save(self, filterdb: "FilterList", namespace: str) -> None:
        """
        If a filter changed, save them all. Reloads, and also calls callback.
        """
        from gramps.gen.filters import CustomFilters
        from gramps.gen.filters import reload_custom_filters

        filterdb.save()
        reload_custom_filters()
        if namespace == "Person":
            model = self.build_model("person")
            widget = self.filter_obj
        elif namespace == "Note":
            model = self.build_model("note")
            widget = self.filter_note
        else:
            return
        if widget is None:
            return
        widget.set_model(model)
        widget.set_active(0)

    def build_model(self, namespace: str) -> "Gtk.ListStore":
        """
        Build a model for the combo box selector.
        """
        from gi.repository import Gtk
        from gi.repository import GObject
        from gramps.gen.filters import CustomFilters

        if namespace == "person":
            # Populate the Person Filter
            entire_db = GenericFilter()
            entire_db.set_name(_("Include all selected people"))
            the_filters = [entire_db]

            if self.person:
                the_filters += self.__define_person_filters()

            if CustomFilters is not None:
                the_filters.extend(CustomFilters.get_filters("Person"))

            model = Gtk.ListStore(GObject.TYPE_STRING, object)
            for item in the_filters:
                model.append(row=[item.get_name(), item])
        elif namespace == "note":
            # Populate the Notes Filter
            entire_db = GenericFilter()
            entire_db.set_name(_("Include all selected notes"))
            notes_filters = [entire_db]
            if CustomFilters is not None:
                notes_filters.extend(CustomFilters.get_filters("Note"))
            model = Gtk.ListStore(GObject.TYPE_STRING, object)
            for item in notes_filters:
                model.append(row=[item.get_name(), item])

        elif namespace == "living":
            model = Gtk.ListStore(GObject.TYPE_STRING, int)
            row = 0
            for label in [
                _("Include all selected people"),
                _("Replace given names of living people"),
                _("Replace complete name of living people"),
                _("Do not include living people"),
            ]:
                model.append(row=[label, row])
                row += 1

        elif namespace == "reference":
            model = Gtk.ListStore(GObject.TYPE_STRING, int)
            row = 0
            for label in [
                _("Include all selected records"),
                _("Do not include records not linked to a selected person"),
            ]:
                model.append(row=[label, row])
                row += 1

        return model


class WriterOptionBoxWithCompression(WriterOptionBox):
    """
    Extends the WriterOptionBox with option for using compression.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Enable compression by default when gzip is available."""
        super().__init__(*args, **kwargs)
        self.use_compression = _gzip_ok
        self.use_compression_check: Gtk.CheckButton | None = None

    def get_use_compression(self) -> bool:
        """Return the applied compression choice."""
        return bool(self.use_compression)

    def get_review_summary(self) -> list[tuple[str, str]]:
        """Include the current compression control and runtime availability."""
        rows = super().get_review_summary()
        enabled = (
            _gzip_ok
            and self.use_compression_check is not None
            and self.use_compression_check.get_active()
        )
        rows.append(
            (
                _("Compression"),
                (
                    _("Unavailable")
                    if not _gzip_ok
                    else (_("Enabled") if enabled else _("Disabled"))
                ),
            )
        )
        return rows

    def get_option_box(self) -> "Gtk.Box":
        """Append the native compression switch."""
        from gi.repository import Gtk

        option_box = super().get_option_box()
        self.use_compression_check = Gtk.CheckButton(label=_("Use Compression"))
        self.use_compression_check.set_active(True)
        self.use_compression_check.set_sensitive(bool(_gzip_ok))
        option_box.pack_start(self.use_compression_check, False, True, 0)
        return option_box

    def parse_options(self) -> None:
        """Apply both the shared filters and the compression choice."""
        super().parse_options()
        if self.use_compression_check:
            self.use_compression = self.use_compression_check.get_active()
