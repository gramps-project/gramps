#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2017       Nick Hall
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
# Standard Python modules
#
# -------------------------------------------------------------------------
from copy import deepcopy
import logging
from typing import Any, Callable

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
from ..managedwindow import ManagedWindow
from ..glade import Glade
from ..listmodel import ListModel
from gramps.gen.errors import ValidationError
from gramps.gen.display.place import displayer as _pd
from gramps.gen.display.place import PlaceFormat
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.config import config

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
#
# EditPlaceFormat
#
# -------------------------------------------------------------------------
class EditPlaceFormat(ManagedWindow):
    def __init__(
        self, uistate: Any, dbstate: Any, track: list[int], callback: Callable[[], None]
    ) -> None:
        """Open detached global format drafts for explicit acceptance or discard."""
        self.title = _("Place Format Editor")
        ManagedWindow.__init__(self, uistate, track, EditPlaceFormat)
        self.callback: Callable[[], None] | None = callback
        self.dbstate = dbstate
        self._db = dbstate.db
        self._db_path = self._db.get_dbname()
        self._db_open = self._db.is_open()
        self._db_readonly = self._db.readonly
        self._original_list = _pd.get_formats()
        self._original_objects = tuple(self._original_list)
        self._baseline = self._snapshot(self._original_list)
        self.formats = deepcopy(self._original_list)
        self._keys = list(range(len(self.formats)))
        self._next_key = len(self.formats)
        self._preference = config.get("preferences.place-format")
        self._default_key = (
            self._preference if 0 <= self._preference < len(self.formats) else None
        )
        self._retired = False
        self._loading = False
        self._publishing = False
        self._uncertain = False
        self._conflicted = False
        self._file_ready = False
        self.top = Glade()
        self.set_window(self.top.toplevel, None, self.title, None)
        self.setup_configs("interface.editplaceformat", 600, 400)
        self.save_button = self.top.get_object("button1")
        self.save_button.set_label(_("_Apply and Close"))
        self.save_button.set_use_underline(True)
        self.window.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.status = Gtk.Label()
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.window.get_content_area().pack_end(self.status, False, False, 6)
        self.default_button = Gtk.Button.new_with_mnemonic(
            _("_Use this format as default")
        )
        self.default_button.connect("clicked", self.cb_choose_default)
        self.window.get_content_area().pack_end(self.default_button, False, False, 6)
        self.default_label = Gtk.Label()
        self.default_label.set_xalign(0)
        self.default_label.set_line_wrap(True)
        self.default_label.set_selectable(True)
        self.window.get_content_area().pack_end(self.default_label, False, False, 6)
        self.top.get_object("add").connect("clicked", self.cb_add)
        self.top.get_object("remove").connect("clicked", self.cb_remove)
        self.top.get_object("name").connect("changed", self.cb_name_changed)
        self.top.get_object("levels").connect("validate", self.cb_validate)
        self.window.connect("response", self.cb_response)
        self.window.connect("destroy", self.cb_retire)
        self.model: ListModel
        self.current_format = None
        try:
            self._file_baseline = _pd.get_format_file_state()
            self._file_ready = True
            self.status.set_text(
                _(
                    "Changes remain a draft until Apply and Close. "
                    "Cancel discards unpublished changes."
                )
            )
        except OSError:
            self._file_baseline = None
            LOG.exception("Unable to capture saved Place format file")
            self.status.set_text(
                _(
                    "Saved Place formats could not be read. Reopen this editor "
                    "after resolving file access; the live catalogue is unchanged."
                )
            )
        self._populate_format_list()
        self.show()

    @staticmethod
    def _snapshot(formats: list[PlaceFormat]) -> tuple[tuple[Any, ...], ...]:
        """Capture all persisted fields without sharing mutable format objects."""
        return tuple(
            (fmt.name, fmt.levels, fmt.language, fmt.street, fmt.reverse)
            for fmt in formats
        )

    def _owner_current(self) -> bool:
        """Require the captured Preferences/tree/catalogue/default context."""
        return (
            not self._retired
            and not self._uncertain
            and not self._conflicted
            and not self._publishing
            and self._file_ready
            and self._context_current()
        )

    def _context_current(self, preference: int | None = None) -> bool:
        """Check the original context at persistence and notification boundaries."""
        return (
            not self._retired
            and self.dbstate.db is self._db
            and self._db.get_dbname() == self._db_path
            and self._db.is_open() == self._db_open
            and self._db.readonly == self._db_readonly
            and _pd.get_formats() is self._original_list
            and tuple(_pd.get_formats()) == self._original_objects
            and self._snapshot(_pd.get_formats()) == self._baseline
            and config.get("preferences.place-format")
            == (self._preference if preference is None else preference)
        )

    def build_menu_names(self, obj: Any) -> tuple[str, None]:
        """Return the existing managed-window label."""
        return (self.title, None)

    def _populate_format_list(self) -> None:
        """Build the native catalogue list from detached rows only."""
        flist = self.top.get_object("format_list")
        self.model = ListModel(
            flist, [(_("Format"), -1, 100)], select_func=self.cb_format_changed
        )
        for fmt in self.formats:
            self.model.add([fmt.name])
        if self.formats:
            selected = (
                self._preference if 0 <= self._preference < len(self.formats) else 0
            )
            self.model.select_row(selected)
        self._refresh_controls()

    def cb_format_changed(self, selection: Gtk.TreeSelection) -> None:
        """Keep invalid active fields in place instead of saving on selection."""
        if self._loading or self._retired:
            return
        if self.current_format is not None and not self._stage_current():
            self._loading = True
            try:
                self.model.select_row(self.current_format)
            finally:
                self._loading = False
            return
        row = self.model.get_selected_row()
        if 0 <= row < len(self.formats):
            self.current_format = row
            self._load_format(self.formats[row])
        self._refresh_controls()
        self.top.get_object("levels").validate(force=True)

    def _refresh_controls(self) -> None:
        """Retain protected Full format and explain stale owner conflicts."""
        if self._retired:
            return
        current = self._owner_current()
        custom = current and self.current_format is not None and self.current_format > 0
        for name in ("remove", "name", "levels", "street", "language", "reverse"):
            self.top.get_object(name).set_sensitive(custom)
        self.top.get_object("add").set_sensitive(current and bool(self.formats))
        self.save_button.set_sensitive(current and bool(self.formats))
        self.default_button.set_sensitive(current and self.current_format is not None)
        if self._default_key is not None:
            name = self.formats[self._keys.index(self._default_key)].name
            self.default_label.set_text(_("Default draft: %s") % name)
        else:
            self.default_label.set_text(
                _("Retained unavailable default: %s (uses Full)") % self._preference
            )
        if (
            self._file_ready
            and not current
            and not self._uncertain
            and not self._conflicted
        ):
            self.status.set_text(
                _(
                    "The original Preferences owner or saved catalogue changed. "
                    "The draft is retained; cancel and reopen to review current formats."
                )
            )

    def cb_name_changed(self, entry: Gtk.Entry) -> None:
        """Update the visible detached row label without publishing it."""
        if self._loading or self._retired:
            return
        store, iter_ = self.model.get_selected()
        if iter_ is not None:
            self.model.set(iter_, [entry.get_text()])
            if self.current_format is not None:
                self.formats[self.current_format].name = entry.get_text()
                self._refresh_controls()

    def cb_choose_default(self, button: Gtk.Button) -> None:
        """Choose a local default identity without changing the saved preference."""
        if not self._owner_current() or not self._stage_current():
            self._refresh_controls()
            return
        if self.current_format is not None:
            self._default_key = self._keys[self.current_format]
            self.status.set_text(
                _("Default draft: %s. Apply and Close saves this choice.")
                % self.formats[self.current_format].name
            )
            self._refresh_controls()

    def cb_validate(
        self, widget: Gtk.Widget | None, text: str
    ) -> ValidationError | None:
        """Keep the established integer/slice/populated-offset validation."""
        for level in text.split(","):
            parts = level.split(":")
            if len(parts) < 1:
                return ValidationError(_("Empty level"))
            if len(parts) > 2:
                return ValidationError(_("Invalid slice"))
            for part in parts:
                integer_str = part.replace("p", "")
                if integer_str != "":
                    try:
                        int(integer_str)
                    except ValueError:
                        return ValidationError(_("Invalid format string"))
        return None

    def _load_format(self, fmt: PlaceFormat) -> None:
        """Load every draft field together, retaining an unavailable street value."""
        self._loading = True
        try:
            self.top.get_object("name").set_text(fmt.name)
            self.top.get_object("levels").set_text(fmt.levels)
            street = self.top.get_object("street")
            street.remove_all()
            self._street_values = [0, 1, 2]
            for label in (_("None"), _("Number Street"), _("Street Number")):
                street.append_text(label)
            if fmt.street not in self._street_values:
                self._street_values.append(fmt.street)
                street.append_text(_("Unavailable street mode %s") % fmt.street)
            street.set_active(self._street_values.index(fmt.street))
            self.top.get_object("language").set_text(fmt.language)
            self.top.get_object("reverse").set_active(fmt.reverse)
        finally:
            self._loading = False

    def _stage_current(self) -> bool:
        """Retain invalid fields while staging a complete valid custom draft."""
        if self.current_format is None or self.current_format == 0:
            return True
        levels = self.top.get_object("levels").get_text()
        error = self.cb_validate(None, levels)
        if error is not None:
            self.status.set_text(str(error))
            self.top.get_object("levels").grab_focus()
            return False
        street = self.top.get_object("street").get_active()
        if not 0 <= street < len(self._street_values):
            self.status.set_text(_("Choose a street format before applying."))
            return False
        fmt = self.formats[self.current_format]
        fmt.name = self.top.get_object("name").get_text()
        fmt.levels = levels
        fmt.street = self._street_values[street]
        fmt.language = self.top.get_object("language").get_text()
        fmt.reverse = self.top.get_object("reverse").get_active()
        return True

    def cb_add(self, button: Gtk.Button) -> None:
        """Add a local format only after retaining a complete current draft."""
        if not self._owner_current() or not self._stage_current():
            self._refresh_controls()
            return
        name = _("New")
        self.formats.append(PlaceFormat(name, ":", "", 0, False))
        self._keys.append(self._next_key)
        self._next_key += 1
        self.model.add([name])
        self.model.select_row(len(self.formats) - 1)

    def cb_remove(self, button: Gtk.Button) -> None:
        """Remove the exact selected draft while preserving Full and saved identity."""
        if not self._owner_current():
            self._refresh_controls()
            return
        store, iter_ = self.model.get_selected()
        row = self.model.get_selected_row()
        if iter_ is not None and row > 0:
            self._loading = True
            self.current_format = None
            del self.formats[row]
            removed_key = self._keys.pop(row)
            if removed_key == self._default_key:
                self._default_key = 0
            self.model.remove(iter_)
            self._loading = False
            self.model.select_row(min(row, len(self.formats) - 1))
            self.cb_format_changed(self.model.selection)

    def cb_response(self, dialog: Gtk.Dialog, response: int) -> None:
        """Accept explicitly; every other response discards unpublished drafts."""
        if response == Gtk.ResponseType.CLOSE:
            self.cb_apply()
        else:
            self.close()

    def cb_apply(self) -> None:
        """Persist the complete catalogue before publishing live formats once."""
        if not self._owner_current() or not self._stage_current():
            self._refresh_controls()
            return
        selected = (
            self._keys.index(self._default_key)
            if self._default_key is not None
            else self._preference
        )
        if self._default_key is None and 0 <= selected < len(self.formats):
            self.status.set_text(
                _(
                    "The retained unavailable default would now refer to a new "
                    "format. Choose a default explicitly before applying."
                )
            )
            return
        if (
            self._snapshot(self.formats) == self._baseline
            and selected == self._preference
        ):
            self._uncertain = True
            try:
                if self.callback is not None:
                    self.callback()
            except Exception:
                LOG.exception("Unchanged Place format completion callback failed")
                if not self._retired:
                    self.status.set_text(
                        _(
                            "The formats are unchanged, but display refresh is unconfirmed. Cancel and reopen Preferences; this callback will not be repeated."
                        )
                    )
                    self._refresh_controls()
            else:
                if not self._retired:
                    self.close()
            return
        prepared = deepcopy(self.formats)
        if not self._owner_current():
            self._refresh_controls()
            return
        self._publishing = True
        try:
            _pd.save_formats(prepared, expected=self._file_baseline)
        except ValidationError as error:
            self._conflicted = True
            self.status.set_text(str(error))
        except Exception:
            LOG.exception("Unable to save detached Place formats")
            try:
                unchanged = _pd.get_format_file_state() == self._file_baseline
            except OSError:
                unchanged = False
            self._uncertain = not unchanged
            self.status.set_text(
                _(
                    "Save completion is unconfirmed. The draft is retained; "
                    "cancel and inspect saved formats before another change."
                )
                if self._uncertain
                else _(
                    "The saved file is unchanged. The draft is retained; correct "
                    "file access and use Apply and Close to retry."
                )
            )
        else:
            self._uncertain = True
            try:
                if not self._context_current():
                    raise ValidationError(
                        _(
                            "The original Preferences owner changed after the formats were saved."
                        )
                    )
                config.set("preferences.place-format", selected)
                if not self._context_current(selected):
                    raise ValidationError(
                        _(
                            "The original Preferences owner changed before live display could be updated."
                        )
                    )
                _pd.set_formats(prepared)
                if self.callback is not None:
                    self.callback()
            except Exception:
                LOG.exception("Saved Place format presentation is unconfirmed")
                if not self._retired:
                    self.status.set_text(
                        _(
                            "The formats were saved, but live display completion "
                            "is unconfirmed. Cancel and reopen Preferences to "
                            "inspect them; this save will not be repeated."
                        )
                    )
            else:
                if not self._retired:
                    self.close()
        finally:
            self._publishing = False
            self._refresh_controls()

    def cb_retire(self, *args: Any) -> None:
        """Release unpublished fields, file baseline and delayed completion."""
        if self._retired:
            return
        self._retired = True
        self.callback = None
        self.formats = []
        self._keys = []
        self._baseline = ()
        self._original_objects = ()
        self._original_list = None
        self._file_baseline = None
        self._db = None
        self._default_key = None

    def close(self, *args: Any) -> None:
        """Discard local drafts on Cancel, Escape, owner close or window close."""
        if self._retired:
            return
        super().close(*args)

    def clean_up(self) -> None:
        """Retire captured drafts after the native managed window closes."""
        self.cb_retire()
        super().clean_up()
