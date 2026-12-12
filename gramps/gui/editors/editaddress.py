#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2009       Gary Burton
# Copyright (C) 2010       Nick Hall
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

"""
The EditAddress module provides the EditAddress class. This provides a
mechanism for the user to edit address information.
"""

# -------------------------------------------------------------------------
#
# Python modules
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
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from .editsecondary import EditSecondary
from gramps.gen.lib import Address, NoteType
from ..glade import Glade
from .displaytabs import CitationEmbedList, NoteTab
from ..widgets import MonitoredDate, MonitoredEntry, PrivacyButton
from gramps.gen.const import URL_MANUAL_SECT3

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

WIKI_HELP_PAGE = URL_MANUAL_SECT3
WIKI_HELP_SEC = _("Address_Editor_dialog", "manual")


# -------------------------------------------------------------------------
#
# EditAddress class
#
# -------------------------------------------------------------------------
class EditAddress(EditSecondary):
    """
    Displays a dialog that allows the user to edit an address.
    """

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int],
        addr: Address,
        callback: Callable[[Address], bool | None] | None,
    ) -> None:
        """
        Displays the dialog box.

        parent - The class that called the Address editor.
        addr - The address that is to be edited
        """
        self._original_address: Address | None = addr
        self._original_state = deepcopy(addr.serialize())
        self._address_db = dbstate.db
        self._address_db_path = self._address_db.get_dbname()
        self._address_retired = False
        self._address_publishing = False
        self._address_uncertain = False
        EditSecondary.__init__(self, dbstate, uistate, track, deepcopy(addr), callback)

    def build_window_key(self, obj: Address) -> int:
        """Keep duplicate-window protection on the original Address identity."""
        return id(self._original_address)

    def _local_init(self) -> None:
        """Build the original native Address fields and draft feedback."""
        self.top = Glade()
        self.set_window(
            self.top.toplevel, self.top.get_object("title"), _("Address Editor")
        )
        self.setup_configs("interface.address", 650, 450)
        self.status = Gtk.Label()
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Address fields and attachments remain a draft until OK. "
                "Cancel discards unpublished changes."
            )
        )
        self.window.get_content_area().pack_end(self.status, False, False, 6)

    def _setup_fields(self) -> None:
        """Bind date, postal/contact fields and privacy to the detached Address."""
        self.addr_start = MonitoredDate(
            self.top.get_object("date_entry"),
            self.top.get_object("date_stat"),
            self.obj.get_date_object(),
            self.uistate,
            self.track,
            self.db.readonly,
        )

        self.street = MonitoredEntry(
            self.top.get_object("street"),
            self.obj.set_street,
            self.obj.get_street,
            self.db.readonly,
        )

        self.city = MonitoredEntry(
            self.top.get_object("city"),
            self.obj.set_city,
            self.obj.get_city,
            self.db.readonly,
        )

        self.locality = MonitoredEntry(
            self.top.get_object("locality"),
            self.obj.set_locality,
            self.obj.get_locality,
            self.db.readonly,
        )

        self.state = MonitoredEntry(
            self.top.get_object("state"),
            self.obj.set_state,
            self.obj.get_state,
            self.db.readonly,
        )

        self.country = MonitoredEntry(
            self.top.get_object("country"),
            self.obj.set_country,
            self.obj.get_country,
            self.db.readonly,
        )

        self.postal = MonitoredEntry(
            self.top.get_object("postal"),
            self.obj.set_postal_code,
            self.obj.get_postal_code,
            self.db.readonly,
        )

        self.phone = MonitoredEntry(
            self.top.get_object("phone"),
            self.obj.set_phone,
            self.obj.get_phone,
            self.db.readonly,
        )

        self.priv = PrivacyButton(
            self.top.get_object("private"), self.obj, self.db.readonly
        )

    def _connect_signals(self) -> None:
        """Retain native Cancel/Help while publishing only through guarded OK."""
        self.define_cancel_button(self.top.get_object("cancel"))
        self.ok_button = self.top.get_object("ok")
        self.define_ok_button(self.ok_button, self.cb_save)
        self.define_help_button(
            self.top.get_object("help"), WIKI_HELP_PAGE, WIKI_HELP_SEC
        )

    def _create_tabbed_pages(self) -> None:
        """
        Create the notebook tabs and inserts them into the main
        window.
        """

        notebook = Gtk.Notebook()

        self.srcref_list = CitationEmbedList(
            self.dbstate,
            self.uistate,
            self.track,
            self.obj.get_citation_list(),
            "address_editor_citations",
        )
        self._add_tab(notebook, self.srcref_list)
        self.track_ref_for_deletion("srcref_list")

        self.note_tab = NoteTab(
            self.dbstate,
            self.uistate,
            self.track,
            self.obj.get_note_list(),
            "address_editor_notes",
            notetype=NoteType.ADDRESS,
        )
        self._add_tab(notebook, self.note_tab)
        self.track_ref_for_deletion("note_tab")

        self._setup_notebook_tabs(notebook)
        notebook.show_all()
        self.top.get_object("vbox").pack_start(notebook, True, True, 0)

    def build_menu_names(self, obj: Address) -> tuple[str, str]:
        """Return the existing native managed-window labels."""
        return (_("Address"), _("Address Editor"))

    def _address_owner_current(self) -> bool:
        """Require the original complete Address and writable owner context."""
        if self._address_retired or self._address_publishing or self._address_uncertain:
            return False
        if (
            self.dbstate.db is not self._address_db
            or not self._address_db.is_open()
            or self._address_db.readonly
            or self._address_db.get_dbname() != self._address_db_path
            or self._original_address is None
            or self._original_address.serialize() != self._original_state
        ):
            return False
        guard = getattr(self.callback, "is_current", None)
        return guard is None or guard()

    def cb_save(self, *args: Any) -> None:
        """Stage a complete accepted Address once without leaking unaccepted edits."""
        if not self._address_owner_current() or self._original_address is None:
            if not self._address_retired:
                self.status.set_text(
                    _(
                        "The original Address, owner or writable tree changed. "
                        "The detached draft is retained; cancel and reopen "
                        "from the current owner."
                    )
                )
            return
        original = self._original_address
        baseline = self._original_state
        candidate = deepcopy(self.obj)
        self._address_publishing = True
        self.ok_button.set_sensitive(False)
        try:
            if getattr(self.callback, "accepts_detached", False):
                accepted = self.callback(candidate)
            else:
                original.unserialize(deepcopy(candidate.serialize()))
                accepted = self.callback(original) if self.callback else None
                if accepted is False:
                    if original.serialize() != candidate.serialize():
                        raise RuntimeError(
                            "Address callback changed the rejected proposal"
                        )
                    original.unserialize(deepcopy(baseline))
        except Exception:
            LOG.exception("Address acceptance completion is unconfirmed")
            self._address_uncertain = True
            if not self._address_retired:
                self.status.set_text(
                    _(
                        "Acceptance completion is unconfirmed. Inspect the owner's "
                        "Addresses before another change; this acceptance "
                        "will not be repeated."
                    )
                )
            return
        finally:
            self._address_publishing = False
        if self._address_retired:
            return
        if accepted is False:
            self.status.set_text(
                _(
                    "The owner refused this change. The detached Address draft is retained."
                )
            )
            self.ok_button.set_sensitive(self._address_owner_current())
            return
        self.close()

    def save(self, *args: Any) -> None:
        """Preserve the existing direct Save entry point."""
        self.cb_save(*args)

    def close(self, *args: Any) -> None:
        """Discard unaccepted fields and evidence membership through native cleanup."""
        if not self._address_retired:
            super().close(*args)

    def _cleanup_on_exit(self) -> None:
        """Release private Address snapshots and owner acceptance callbacks."""
        retire = getattr(self.callback, "retire", None)
        if retire is not None:
            retire()
        self._address_retired = True
        self._original_address = None
        self._original_state = None
        self._address_db = None
        self._address_db_path = None
        self.old_obj = None
        super()._cleanup_on_exit()
