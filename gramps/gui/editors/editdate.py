#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
# Copyright (C) 2009       Douglas S. Blank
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
Date editing module for Gramps.

The EditDate provides visual feedback to the user to indicate if
the associated GtkEntry box contains a valid date.
Red means that the date is not valid, and will be viewed as a text string
instead of a date.

The DateEditor provides a dialog in which the date can be
unambiguously built using UI controls such as menus and spin buttons.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------


# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging
from typing import Any

# -------------------------------------------------------------------------
#
# GNOME modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config
from gramps.gen.lib.date import Date, DateError, calendar_has_fixed_newyear, Today
from gramps.gen.datehandler import displayer
from gramps.gen.const import URL_MANUAL_SECT1
from ..display import display_help
from ..managedwindow import ManagedWindow
from ..glade import Glade
from ..fieldhelp import set_date_control_help

LOG = logging.getLogger(".EditDate")
_ = glocale.translation.sgettext
# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
MOD_TEXT = (
    (Date.MOD_NONE, _("Regular")),
    (Date.MOD_BEFORE, _("Before")),
    (Date.MOD_AFTER, _("After")),
    (Date.MOD_ABOUT, _("About")),
    (Date.MOD_RANGE, _("Range")),
    (Date.MOD_FROM, _("From")),
    (Date.MOD_TO, _("To")),
    (Date.MOD_SPAN, _("Span")),
    (Date.MOD_TEXTONLY, _("Text only")),
)

QUAL_TEXT = (
    (Date.QUAL_NONE, _("Regular")),
    (Date.QUAL_ESTIMATED, _("Estimated")),
    (Date.QUAL_CALCULATED, _("Calculated")),
)

CAL_TO_MONTHS_NAMES = {
    Date.CAL_GREGORIAN: displayer.short_months,
    Date.CAL_JULIAN: displayer.short_months,
    Date.CAL_HEBREW: displayer.hebrew,
    Date.CAL_FRENCH: displayer.french,
    Date.CAL_PERSIAN: displayer.persian,
    Date.CAL_ISLAMIC: displayer.islamic,
    Date.CAL_SWEDISH: displayer.swedish,
}

WIKI_HELP_PAGE = URL_MANUAL_SECT1
WIKI_HELP_SEC = _("Editing_dates", "manual")


# -------------------------------------------------------------------------
#
# EditDate
#
# -------------------------------------------------------------------------
class EditDate(ManagedWindow):
    """
    Dialog allowing to build the date precisely, to correct possible
    limitations of parsing and/or underlying structure of :class:`.Date`.
    """

    def __init__(self, date: Date, uistate: Any, track: list) -> None:
        """
        Initiate and display the dialog.
        """
        ManagedWindow.__init__(self, uistate, track, self)

        # Create self.date as a copy of the given Date object.
        self.date = Date(date)
        self._controls_calendar = self.date.get_calendar()
        self._updating_date = False
        self._switching_dual = False
        self._calendar_transition_error = ""
        self.validated_date: Date | None = None
        self.return_date: Date | None = None

        self.top = Glade()

        self.set_window(
            self.top.toplevel, self.top.get_object("title"), _("Date selection")
        )
        self.setup_configs("interface.editdate", 620, 320)

        self.statusbar = self.top.get_object("statusbar")
        self.ok_button = self.top.get_object("ok_button")
        self.calendar_box = self.top.get_object("calendar_box")
        for name in Date.ui_calendar_names:
            self.calendar_box.get_model().append([name])

        self.new_year = self.top.get_object("newyear")
        self.new_year.set_text(self.date.newyear_to_str())

        cal = self.date.get_calendar()
        self.calendar_box.set_active(cal)
        self.align_newyear_ui_with_calendar(cal)
        self.calendar_box.connect("changed", self.cb_switch_calendar)

        self.quality_box = self.top.get_object("quality_box")
        for item_number, item in enumerate(QUAL_TEXT):
            self.quality_box.append_text(item[1])
            if self.date.get_quality() == item[0]:
                self.quality_box.set_active(item_number)

        self.type_box = self.top.get_object("type_box")
        for item_number, item in enumerate(MOD_TEXT):
            self.type_box.append_text(item[1])
            if self.date.get_modifier() == item[0]:
                self.type_box.set_active(item_number)
        self.type_box.connect("changed", self.cb_switch_type)

        self.start_month_box = self.top.get_object("start_month_box")
        self.stop_month_box = self.top.get_object("stop_month_box")
        month_names = CAL_TO_MONTHS_NAMES[self.date.get_calendar()]
        for name in month_names:
            self.start_month_box.append_text(name)
            self.stop_month_box.append_text(name)
        self.start_month_box.set_active(self.date.get_month())
        self.stop_month_box.set_active(self.date.get_stop_month())

        self.start_day = self.top.get_object("start_day")
        self.start_day.set_value(self.date.get_day())
        self.start_year = self.top.get_object("start_year")
        self.start_year.set_value(self.date.get_year())

        self.stop_day = self.top.get_object("stop_day")
        self.stop_day.set_value(self.date.get_stop_day())
        self.stop_year = self.top.get_object("stop_year")
        self.stop_year.set_value(self.date.get_stop_year())

        self.dual_dated = self.top.get_object("dualdated")

        # The following is not described in the glade file.
        # glade is not for Gtk4.
        table48 = self.top.get_object("table48")
        self.first_date = Gtk.Calendar()
        self.first_date.set_display_options(
            Gtk.CalendarDisplayOptions.SHOW_DAY_NAMES
            | Gtk.CalendarDisplayOptions.SHOW_HEADING
        )
        self.first_date.connect(
            "day-selected", self.cb_date_change_in_calendar, "start"
        )
        self.second_date = Gtk.Calendar()
        self.second_date.set_display_options(
            Gtk.CalendarDisplayOptions.SHOW_DAY_NAMES
            | Gtk.CalendarDisplayOptions.SHOW_HEADING
        )
        self.second_date.connect(
            "day-selected", self.cb_date_change_in_calendar, "stop"
        )
        for control in (
            self.calendar_box,
            self.new_year,
            self.quality_box,
            self.type_box,
            self.start_month_box,
            self.stop_month_box,
            self.start_day,
            self.start_year,
            self.stop_day,
            self.stop_year,
            self.dual_dated,
            self.first_date,
            self.second_date,
        ):
            set_date_control_help(control)
        table48.attach(self.first_date, 0, 6, 3, 6)
        table48.attach(self.second_date, 3, 6, 5, 6)
        self.ofdate = self.first_date.get_date()
        self.osdate = self.second_date.get_date()
        self.showcal = True

        # Disable second date controls if not compound date
        if not self.date.is_compound():
            self.stop_day.set_sensitive(0)
            self.stop_month_box.set_sensitive(0)
            self.stop_year.set_sensitive(0)
            self.second_date.set_sensitive(0)

        # Disable the rest of controls if a text-only date
        if self.date.get_modifier() == Date.MOD_TEXTONLY:
            self.start_day.set_sensitive(0)
            self.start_month_box.set_sensitive(0)
            self.start_year.set_sensitive(0)
            self.calendar_box.set_sensitive(0)
            self.quality_box.set_sensitive(0)
            self.dual_dated.set_sensitive(0)
            self.new_year.set_sensitive(0)
            self.first_date.set_sensitive(0)
            self.second_date.set_sensitive(0)

        self.text_entry = self.top.get_object("date_text_entry")
        self.text_entry.set_text(self.date.get_text())

        if self.date.get_slash():
            self.dual_dated.set_active(1)
            self.calendar_box.set_sensitive(0)
            self.calendar_box.set_active(Date.CAL_JULIAN)
        self.dual_dated.connect("toggled", self.cb_switch_dual_dated)

        # Use the calendar from user preferences for new dates only.
        if self.date.is_empty():
            cal = config.get("preferences.calendar-format-input")
            self.calendar_box.set_active(cal)
            self.type_box.set_active(0)

        # The dialog is modal -- since dates don't have names, we don't
        # want to have several open dialogs, since then the user will
        # loose track of which is which. Much like opening files.

        for obj in self.top.get_objects():
            if obj != self.ok_button:
                for signal in ["changed", "value-changed"]:
                    try:
                        obj.connect_after(signal, self.cb_revalidate)
                    except TypeError:
                        # some of them don't support the signal, ignore them...
                        pass
        self.revalidate()
        self.show()

        while True:
            response = self.window.run()
            LOG.debug("response: {0}".format(response))
            if response == Gtk.ResponseType.HELP:
                display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)
            elif response == Gtk.ResponseType.DELETE_EVENT:
                break
            else:
                if response == Gtk.ResponseType.OK:
                    # if the user pressed OK/enter while inside an edit field,
                    # e.g., the year,
                    # build_date_from_ui won't pick up the new text in the
                    # run of revalidate that allowed the OK!
                    if not self.revalidate():
                        continue
                    self.return_date = Date()
                    self.return_date.copy(self.validated_date)
                self.close()
                break

    def show_on_calendar(self, calendar: Gtk.Calendar, date: Date) -> None:
        """Render a detached Gregorian preview without accepting a date."""
        if self.calendar_box.get_active() != Date.CAL_GREGORIAN:
            return
        date = date.to_calendar("gregorian")
        year = date.get_year()
        if year < 0:  # Gtk.Calendar only works for positive years
            date = Today()
            year = date.get_year()
        month = date.get_month()
        if month > 0 and month < 13:
            month -= 1
        else:
            month = 0
        if not self.showcal:
            # not set a date for any calendar other than the Gregorian calendar
            # only true after calendar change
            return
        calendar.select_month(month, date.get_year())
        calendar.select_day(date.get_day())

    def cb_date_change_in_calendar(
        self, calendar: Gtk.Calendar, date: str
    ) -> bool | None:
        """Apply a user calendar choice while ignoring programmatic rendering."""
        if self._updating_date or self.calendar_box.get_active() != Date.CAL_GREGORIAN:
            return None
        current = calendar.get_date()
        previous = self.ofdate if date == "start" else self.osdate
        if current == previous:
            return False
        newdate = Date(current.year, current.month + 1, current.day)
        newdate = newdate.to_calendar(self.calendar_box.get_active())
        self._updating_date = True
        try:
            if date == "start":
                if previous.day != current.day:
                    self.start_day.set_value(newdate.get_day())
                if previous.month != current.month:
                    self.start_month_box.set_active(newdate.get_month())
                if previous.year != current.year:
                    self.start_year.set_value(newdate.get_year())
                self.ofdate = current
            else:
                if previous.day != current.day:
                    self.stop_day.set_value(newdate.get_day())
                if previous.month != current.month:
                    self.stop_month_box.set_active(newdate.get_month())
                if previous.year != current.year:
                    self.stop_year.set_value(newdate.get_year())
                self.osdate = current
        finally:
            self._updating_date = False
        self.cb_revalidate(calendar)
        return None

    def cb_revalidate(self, obj: Any = None) -> bool:
        """Validate a detached draft and apply one consistent sensitivity policy."""
        if self._updating_date:
            return self.validated_date is not None
        if obj is self.calendar_box and self._calendar_transition_error:
            return self.validated_date is not None
        self._calendar_transition_error = ""
        try:
            dat = self._candidate_from_controls()
            self.validated_date = dat
            self.ok_button.set_sensitive(1)
            self.statusbar.pop(1)
            self._sync_sensitivity(True)
            self._preview_calendars()
            return True
        except (DateError, ValueError, IndexError, OverflowError) as error:
            self._show_date_error(str(error))
            return False

    def revalidate(self, obj: Any = None) -> bool:
        """Retain the original validation entry point used by native acceptance."""
        return self.cb_revalidate(obj)

    def date_change_in_calendar(self, calendar: Gtk.Calendar, date: str) -> bool | None:
        """Retain the original native calendar callback entry point."""
        return self.cb_date_change_in_calendar(calendar, date)

    def build_menu_names(self, obj):
        """
        Define the menu entry for the :class:`.ManagedWindow`
        """
        return (_("Date selection"), None)

    def build_date_from_ui(self, calendar: int | None = None) -> tuple:
        """
        Collect information from the UI controls and return
        the quality, modifier, calendar, value, text and New Year without rendering.
        """
        # It is important to not set date based on these controls.
        # For example, changing the caledar makes the date inconsistent
        # until the callback of the calendar menu is finished.
        # We need to be able to use this function from that callback,
        # so here we just report on the state of all widgets, without
        # actually modifying the date yet.
        modifier = MOD_TEXT[self.type_box.get_active()][0]
        text = self.text_entry.get_text()

        if modifier == Date.MOD_TEXTONLY:
            return (
                Date.QUAL_NONE,
                Date.MOD_TEXTONLY,
                Date.CAL_GREGORIAN,
                Date.EMPTY,
                text,
                Date.NEWYEAR_JAN1,
            )

        quality = QUAL_TEXT[self.quality_box.get_active()][0]

        selected_calendar = (
            self.calendar_box.get_active() if calendar is None else calendar
        )

        value: (
            tuple[int, int, int, bool] | tuple[int, int, int, bool, int, int, int, bool]
        )
        if modifier in (Date.MOD_RANGE, Date.MOD_SPAN):
            value = (
                self.start_day.get_value_as_int(),
                self.start_month_box.get_active(),
                self.start_year.get_value_as_int(),
                self.dual_dated.get_active(),
                self.stop_day.get_value_as_int(),
                self.stop_month_box.get_active(),
                self.stop_year.get_value_as_int(),
                self.dual_dated.get_active(),
            )
        else:
            value = (
                self.start_day.get_value_as_int(),
                self.start_month_box.get_active(),
                self.start_year.get_value_as_int(),
                self.dual_dated.get_active(),
            )
        newyear = Date.newyear_to_code(self.new_year.get_text())
        return (quality, modifier, selected_calendar, value, text, newyear)

    def _candidate_from_controls(self, calendar: int | None = None) -> Date:
        """Capture pending numeric edits and validate without mutating a prior Date."""
        previous = self._updating_date
        self._updating_date = True
        try:
            for spin in (
                self.start_day,
                self.start_year,
                self.stop_day,
                self.stop_year,
            ):
                spin.update()
            quality, modifier, cal, value, text, newyear = self.build_date_from_ui(
                calendar
            )
            candidate = Date(self.date)
            candidate.set(
                quality=quality,
                modifier=modifier,
                calendar=cal,
                value=value,
                text=text,
                newyear=newyear,
            )
            candidate.set_text_value(text)
            return candidate
        finally:
            self._updating_date = previous

    def _show_date_error(self, detail: str) -> None:
        """Invalidate acceptance while retaining all entered draft values."""
        self.validated_date = None
        self.ok_button.set_sensitive(False)
        self._sync_sensitivity(False)
        self.statusbar.pop(1)
        self.statusbar.push(
            1,
            _("Correct the date or choose Text only. %s") % detail,
        )

    def _sync_sensitivity(self, valid: bool) -> None:
        """Keep modifier, calendar, dual-date and fixed-New-Year rules consistent."""
        modifier = MOD_TEXT[self.type_box.get_active()][0]
        numeric = modifier != Date.MOD_TEXTONLY
        compound = modifier in (Date.MOD_RANGE, Date.MOD_SPAN)
        cal = self.calendar_box.get_active()
        gregorian = cal == Date.CAL_GREGORIAN
        for control in (
            self.start_day,
            self.start_month_box,
            self.start_year,
            self.quality_box,
            self.dual_dated,
        ):
            control.set_sensitive(numeric)
        for control in (self.stop_day, self.stop_month_box, self.stop_year):
            control.set_sensitive(numeric and compound)
        self.calendar_box.set_sensitive(
            numeric and valid and not self.dual_dated.get_active()
        )
        self.new_year.set_sensitive(numeric and not calendar_has_fixed_newyear(cal))
        self.first_date.set_sensitive(numeric and gregorian)
        self.second_date.set_sensitive(numeric and compound and gregorian)

    def _preview_calendars(self) -> None:
        """Update Gregorian previews after validation without recursively editing fields."""
        if self.calendar_box.get_active() != Date.CAL_GREGORIAN:
            return
        modifier = MOD_TEXT[self.type_box.get_active()][0]
        if modifier == Date.MOD_TEXTONLY:
            return
        self._updating_date = True
        try:
            for widget, year, month, day in (
                (
                    self.first_date,
                    self.start_year,
                    self.start_month_box,
                    self.start_day,
                ),
                (self.second_date, self.stop_year, self.stop_month_box, self.stop_day),
            ):
                if widget is self.second_date and modifier not in (
                    Date.MOD_RANGE,
                    Date.MOD_SPAN,
                ):
                    continue
                preview = Date(
                    year.get_value_as_int(), month.get_active(), day.get_value_as_int()
                )
                self.show_on_calendar(widget, preview)
            self.ofdate = self.first_date.get_date()
            self.osdate = self.second_date.get_date()
        finally:
            self._updating_date = False

    def cb_switch_type(self, obj: Any) -> None:
        """Revalidate a modifier change without erasing inactive draft fields."""
        if not self._updating_date:
            self.cb_revalidate(obj)

    def switch_type(self, obj: Any) -> None:
        """Retain the original modifier callback entry point."""
        self.cb_switch_type(obj)

    def cb_switch_dual_dated(self, obj: Gtk.ToggleButton) -> None:
        """Keep native dual dates in Julian controls without re-enabling text dates."""
        if self._updating_date:
            return
        if MOD_TEXT[self.type_box.get_active()][0] != Date.MOD_TEXTONLY:
            if self.dual_dated.get_active():
                self._switching_dual = True
                try:
                    self.calendar_box.set_active(Date.CAL_JULIAN)
                finally:
                    self._switching_dual = False
                if self._controls_calendar != Date.CAL_JULIAN:
                    self._updating_date = True
                    try:
                        self.dual_dated.set_active(False)
                    finally:
                        self._updating_date = False
                    self._sync_sensitivity(self.validated_date is not None)
                    return
        self.cb_revalidate(obj)

    def switch_dual_dated(self, obj: Gtk.ToggleButton) -> None:
        """Retain the original dual-year callback entry point."""
        self.cb_switch_dual_dated(obj)

    def align_newyear_ui_with_calendar(self, cal: int) -> None:
        """Align initial New Year controls before change handlers are connected."""
        if calendar_has_fixed_newyear(cal):
            LOG.debug("new year disabled for cal {0}".format(cal))
            self.new_year.set_sensitive(0)
            self.new_year.set_text("")
        else:
            LOG.debug("new year enabled for cal {0}".format(cal))
            self.new_year.set_sensitive(1)

    def cb_switch_calendar(self, obj: Gtk.ComboBox) -> None:
        """Prepare a complete conversion before replacing the current draft controls."""
        if self._updating_date:
            return
        old_cal = self._controls_calendar
        new_cal = self.calendar_box.get_active()
        if new_cal == old_cal:
            return
        prior_date = self.date
        snapshot = self._capture_control_state()
        try:
            if new_cal not in CAL_TO_MONTHS_NAMES:
                raise DateError(_("Choose an available calendar."))
            # The selector already changed, but all date/New Year fields still
            # describe old_cal. Capture them before any sensitivity/rendering.
            candidate = self._candidate_from_controls(old_cal)
            if candidate.get_modifier() == Date.MOD_TEXTONLY:
                new_cal = Date.CAL_GREGORIAN
            elif candidate.is_empty():
                candidate.set_calendar(new_cal)
                if calendar_has_fixed_newyear(new_cal):
                    candidate.set_new_year(Date.NEWYEAR_JAN1)
                candidate.recalc_sort_value()
            elif candidate.get_calendar() != new_cal:
                candidate.convert_calendar(new_cal)
            new_cal = candidate.get_calendar()
            months = CAL_TO_MONTHS_NAMES[new_cal]
            start_model = self._month_model(self.start_month_box, months)
            stop_model = self._month_model(self.stop_month_box, months)
            self._check_control_bounds(candidate, len(months))

            self._updating_date = True
            try:
                self.calendar_box.set_active(new_cal)
                self.start_month_box.set_model(start_model)
                self.stop_month_box.set_model(stop_model)
                self.start_day.set_value(candidate.get_day())
                self.start_month_box.set_active(candidate.get_month())
                self.start_year.set_value(candidate.get_year())
                self.stop_day.set_value(candidate.get_stop_day())
                self.stop_month_box.set_active(candidate.get_stop_month())
                self.stop_year.set_value(candidate.get_stop_year())
                self.new_year.set_text(candidate.newyear_to_str())
                self.dual_dated.set_active(candidate.get_slash())
                self._controls_calendar = new_cal
                self.showcal = new_cal == Date.CAL_GREGORIAN
                self.date = Date(candidate)
            finally:
                self._updating_date = False
        except Exception as error:
            LOG.exception("Could not apply native calendar transition")
            self.date = prior_date
            self._controls_calendar = old_cal
            detail = _("The calendar change was not applied: %s") % error
            if self._switching_dual:
                snapshot["dual"] = False
            try:
                self._restore_control_state(snapshot, old_cal)
            except Exception as restore_error:
                LOG.exception("Could not restore date controls")
                detail += (
                    "\n" + _("Date controls could not be restored: %s") % restore_error
                )
                self._show_date_error(detail)
            else:
                self.cb_revalidate()
                self.statusbar.pop(1)
                self.statusbar.push(1, detail)
            self._calendar_transition_error = detail
            return
        self.cb_revalidate(obj)

    def switch_calendar(self, obj: Gtk.ComboBox) -> None:
        """Retain the original native calendar callback entry point."""
        self.cb_switch_calendar(obj)

    def _month_model(
        self, combo: Gtk.ComboBoxText, names: tuple | list
    ) -> Gtk.ListStore:
        """Prepare complete translated month rows using the native model schema."""
        source = combo.get_model()
        columns = source.get_n_columns()
        model = Gtk.ListStore(
            *(source.get_column_type(index) for index in range(columns))
        )
        for name in names:
            model.append([name] + [None] * (columns - 1))
        return model

    def _check_control_bounds(self, candidate: Date, months: int) -> None:
        """Reject conversions that native controls would silently clamp."""
        for spin, value in (
            (self.start_day, candidate.get_day()),
            (self.start_year, candidate.get_year()),
            (self.stop_day, candidate.get_stop_day()),
            (self.stop_year, candidate.get_stop_year()),
        ):
            adjustment = spin.get_adjustment()
            if not adjustment.get_lower() <= value <= adjustment.get_upper():
                raise DateError(
                    _("The converted date is outside this editor's numeric range.")
                )
        if not (
            0 <= candidate.get_month() < months
            and 0 <= candidate.get_stop_month() < months
        ):
            raise DateError(
                _("The converted month is unavailable in the selected calendar.")
            )

    def _capture_control_state(self) -> dict:
        """Retain original models and literal fields for failed transition recovery."""
        return {
            "start_model": self.start_month_box.get_model(),
            "stop_model": self.stop_month_box.get_model(),
            "start_month": self.start_month_box.get_active(),
            "stop_month": self.stop_month_box.get_active(),
            "spins": tuple(
                (spin, spin.get_value(), spin.get_text())
                for spin in (
                    self.start_day,
                    self.start_year,
                    self.stop_day,
                    self.stop_year,
                )
            ),
            "newyear": self.new_year.get_text(),
            "dual": self.dual_dated.get_active(),
            "showcal": self.showcal,
        }

    def _restore_control_state(self, state: dict, calendar: int) -> None:
        """Restore the old selector and draft without applying another conversion."""
        self._updating_date = True
        try:
            self.calendar_box.set_active(calendar)
            self.start_month_box.set_model(state["start_model"])
            self.stop_month_box.set_model(state["stop_model"])
            self.start_month_box.set_active(state["start_month"])
            self.stop_month_box.set_active(state["stop_month"])
            for spin, value, text in state["spins"]:
                spin.set_value(value)
                spin.set_text(text)
            self.new_year.set_text(state["newyear"])
            self.dual_dated.set_active(state["dual"])
            self.showcal = state["showcal"]
        finally:
            self._updating_date = False
