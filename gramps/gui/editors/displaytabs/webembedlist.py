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
# Standard Python modules
#
# -------------------------------------------------------------------------
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import GObject
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps classes
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib import Url
from gramps.gen.errors import WindowActiveError
from ...ddtargets import DdTargets
from .webmodel import WebModel
from .embeddedlist import EmbeddedList, TEXT_COL, MARKUP_COL, ICON_COL
from ..editsecondary import OwnerDetailAcceptance

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# UrlAcceptance
#
# -------------------------------------------------------------------------
class UrlAcceptance(OwnerDetailAcceptance):
    """Bind one detached Internet Address draft to its exact native owner."""

    def __init__(self, owner: Any, url: Url, adding: bool) -> None:
        """Capture the original ordered list, complete URL and tree."""
        super().__init__(owner, url, adding, lambda: owner._url_live)


# -------------------------------------------------------------------------
#
# WebEmbedList
#
# -------------------------------------------------------------------------
class WebEmbedList(EmbeddedList):
    _HANDLE_COL = 4
    _DND_TYPE = DdTargets.URL

    _MSG = {
        "add": _("Create and add a new web address"),
        "del": _("Remove the existing web address"),
        "edit": _("Edit the selected web address"),
        "up": _("Move the selected web address upwards"),
        "down": _("Move the selected web address downwards"),
        "jump": _("Jump to the selected web address"),
    }

    # index = column in model. Value =
    #  (name, sortcol in model, width, markup/text, weigth_col
    _column_names = [
        (_("Type"), 0, 100, TEXT_COL, -1, None),
        (_("Path"), 1, 200, TEXT_COL, -1, None),
        (_("Description"), 2, 150, TEXT_COL, -1, None),
        (_("Private"), 3, 30, ICON_COL, -1, "gramps-lock"),
    ]

    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int],
        data: list[Url],
        config_key: str,
    ) -> None:
        """Retain native URL rows and the original owner lifecycle."""
        self.data = data
        self._url_live = True
        self._url_database = dbstate.db
        self._url_scroll_sources: set[int] = set()
        EmbeddedList.__init__(
            self,
            dbstate,
            uistate,
            track,
            _("_Internet"),
            WebModel,
            config_key,
            move_buttons=True,
            jump_button=True,
        )
        self.connect("destroy", self.cb_url_retire)

    def cb_url_retire(self, *args: Any) -> None:
        """Reject delayed acceptance and cancel scroll callbacks on owner close."""
        self._url_live = False
        for source in self._url_scroll_sources:
            GLib.source_remove(source)
        self._url_scroll_sources.clear()

    def clean_up(self) -> None:
        """Retire before native tab cleanup removes its GTK references."""
        self.cb_url_retire()
        super().clean_up()

    def _queue_url_scroll(self, url: Url) -> None:
        """Scroll to the accepted identity only while the same owner stays live."""
        data = self.get_data()
        source_id: list[int] = []

        def cb_scroll() -> bool:
            """Locate the accepted object in the current visible model once."""
            self._url_scroll_sources.discard(source_id[0])
            if (
                not self._url_live
                or self.dbstate.db is not self._url_database
                or not self._url_database.is_open()
                or self.get_data() is not data
            ):
                return False
            model = self.tree.get_model()
            for row in model:
                if row[self._HANDLE_COL] is url:
                    self.tree.scroll_to_cell(model.get_path(row.iter))
                    break
            return False

        source_id.append(GLib.idle_add(cb_scroll))
        self._url_scroll_sources.add(source_id[0])

    def get_icon_name(self):
        return "gramps-url"

    def get_data(self):
        return self.data

    def column_order(self):
        return ((1, 3), (1, 0), (1, 1), (1, 2))

    def add_button_clicked(self, obj: Any) -> None:
        """Open a detached addition bound to this original ordered list."""
        from .. import EditUrl

        url = Url()
        accept = UrlAcceptance(self, url, True)
        if not accept.is_current():
            accept.retire()
            return
        try:
            EditUrl(self.dbstate, self.uistate, self.track, "", url, accept)
        except WindowActiveError:
            accept.retire()

    def add_callback(self, url: Url) -> None:
        """Append an accepted full URL and retain the native owner Save boundary."""
        data = self.get_data()
        data.append(url)
        self.changed = True
        self.rebuild()
        self._queue_url_scroll(url)

    def edit_button_clicked(self, obj: Any) -> None:
        """Edit the selected identity without changing its owner before OK."""
        from .. import EditUrl

        url = self.get_selected()
        if url:
            accept = UrlAcceptance(self, url, False)
            if not accept.is_current():
                accept.retire()
                return
            try:
                EditUrl(self.dbstate, self.uistate, self.track, "", url, accept)
            except WindowActiveError:
                accept.retire()

    def edit_callback(self, url: Url) -> None:
        """Refresh the accepted same-object edit without saving its owner."""
        self.changed = True
        self.rebuild()

    def get_popup_menu_items(self):
        return [
            (True, _("_Add"), self.add_button_clicked),
            (False, _("_Edit"), self.edit_button_clicked),
            (True, _("_Remove"), self.del_button_clicked),
            (True, _("_Jump to"), self.jump_button_clicked),
        ]

    def jump_button_clicked(self, obj):
        from ...display import display_url

        url = self.get_selected()
        if url.get_path():
            display_url(url.get_path())
