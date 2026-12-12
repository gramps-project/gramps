#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
#               2009       Gary Burton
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
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from .editsecondary import EditSecondary
from ..widgets import MonitoredEntry, PrivacyButton, MonitoredDataType
from ..glade import Glade
from gramps.gen.lib import Url
from gramps.gen.const import URL_MANUAL_SECT1

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

WIKI_HELP_PAGE = URL_MANUAL_SECT1
WIKI_HELP_SEC = _("Internet_Address_Editor", "manual")


# -------------------------------------------------------------------------
#
# EditUrl class
#
# -------------------------------------------------------------------------
class EditUrl(EditSecondary):
    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int],
        name: str,
        url: Url,
        callback: Callable[[Url], bool | None] | None,
    ) -> None:
        """Author a detached URL while preserving the native constructor contract."""
        self._original_url: Url | None = url
        self._original_state = deepcopy(url.serialize())
        self._url_db = dbstate.db
        self._url_db_path = self._url_db.get_dbname()
        self._url_retired = False
        self._url_publishing = False
        self._url_uncertain = False
        EditSecondary.__init__(self, dbstate, uistate, track, Url(url), callback)

    def build_window_key(self, obj: Url) -> int:
        """Keep duplicate-window detection bound to the original URL identity."""
        return id(self._original_url)

    def _local_init(self) -> None:
        """Build the native fields and a retained-draft explanation."""
        self.top = Glade()
        self.jump = self.top.get_object("jump")

        self.set_window(
            self.top.toplevel,
            self.top.get_object("title"),
            _("Internet Address Editor"),
        )
        self.setup_configs("interface.url", 600, 150)
        self.status = Gtk.Label()
        self.status.set_xalign(0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Changes remain an Internet Address draft until OK. Cancel discards them."
            )
        )
        self.window.get_content_area().pack_end(self.status, False, False, 6)

    def _connect_signals(self) -> None:
        """Retain native explicit Jump, acceptance, cancellation and Help."""
        self.jump.connect("clicked", self.jump_to)
        self.define_cancel_button(self.top.get_object("button125"))
        self.ok_button = self.top.get_object("button124")
        self.define_ok_button(self.ok_button, self.cb_save)
        self.define_help_button(
            self.top.get_object("button130"), WIKI_HELP_PAGE, WIKI_HELP_SEC
        )

    def jump_to(self, obj: Any) -> None:
        """Follow the draft address only through the existing explicit action."""
        if self._url_retired:
            return
        if self.obj.get_path():
            from ..display import display_url

            display_url(self.obj.get_path())

    def _setup_fields(self) -> None:
        """Bind every full URL field to the detached object only."""
        self.des = MonitoredEntry(
            self.top.get_object("url_des"),
            self.obj.set_description,
            self.obj.get_description,
            self.db.readonly,
        )

        self.addr = MonitoredEntry(
            self.top.get_object("url_addr"),
            self.obj.set_path,
            self.obj.get_path,
            self.db.readonly,
        )
        tooltip = _(
            "The internet address as needed to navigate to it, eg. {gramps_url}"
        ).format(gramps_url="https://gramps-project.org")
        self.top.get_object("url_addr").set_tooltip_text(tooltip)

        self.priv = PrivacyButton(
            self.top.get_object("priv"), self.obj, self.db.readonly
        )

        self.type_sel = MonitoredDataType(
            self.top.get_object("type"),
            self.obj.set_type,
            self.obj.get_type,
            self.db.readonly,
            self.db.get_url_types(),
        )

    def build_menu_names(self, obj: Url) -> tuple[str, str]:
        """Return the original native managed-window labels."""
        etitle = _("Internet Address Editor")
        return (etitle, etitle)

    def _url_owner_current(self) -> bool:
        """Require the original writable tree, URL and optional owner guard."""
        if self._url_retired or self._url_uncertain or self._url_publishing:
            return False
        if (
            self.dbstate.db is not self._url_db
            or not self._url_db.is_open()
            or self._url_db.readonly
            or self._url_db.get_dbname() != self._url_db_path
            or self._original_url is None
            or self._original_url.serialize() != self._original_state
        ):
            return False
        guard = getattr(self.callback, "is_current", None)
        return guard is None or guard()

    def cb_save(self, *args: Any) -> None:
        """Accept once, keeping rejected drafts separate from their owner."""
        if not self._url_owner_current() or self._original_url is None:
            if not self._url_retired:
                self.status.set_text(
                    _(
                        "The original URL, owner or writable tree changed. The "
                        "draft is retained; cancel and reopen it from the current owner."
                    )
                )
            return
        original = self._original_url
        baseline = self._original_state
        candidate = Url(self.obj)
        self._url_publishing = True
        self.ok_button.set_sensitive(False)
        detached_callback = getattr(self.callback, "accepts_detached", False)
        try:
            if detached_callback:
                accepted = self.callback(candidate)
            else:
                original.unserialize(deepcopy(candidate.serialize()))
                accepted = self.callback(original) if self.callback else None
                if accepted is False:
                    if original.serialize() != candidate.serialize():
                        raise RuntimeError("URL callback changed the rejected proposal")
                    original.unserialize(deepcopy(baseline))
        except Exception:
            LOG.exception("Internet Address acceptance completion is unconfirmed")
            self._url_uncertain = True
            if not self._url_retired:
                self.status.set_text(
                    _(
                        "Acceptance completion is unconfirmed. Inspect the owner's "
                        "Internet addresses before another change; this acceptance "
                        "will not be repeated."
                    )
                )
            return
        finally:
            self._url_publishing = False
        if self._url_retired:
            return
        if accepted is False:
            self.status.set_text(
                _(
                    "The owner refused this change. The detached draft is retained for review."
                )
            )
            self.ok_button.set_sensitive(self._url_owner_current())
            return
        self.close()

    def save(self, *args: Any) -> None:
        """Preserve the existing direct Save entry point."""
        self.cb_save(*args)

    def close(self, *args: Any) -> None:
        """Discard the detached draft through native secondary-editor cleanup."""
        if not self._url_retired:
            super().close(*args)

    def _cleanup_on_exit(self) -> None:
        """Release captured URL content and any guarded acceptance callback."""
        retire = getattr(self.callback, "retire", None)
        if retire is not None:
            retire()
        self._url_retired = True
        self._original_url = None
        self._original_state = None
        self._url_db = None
        self._url_db_path = None
        self.old_obj = None
        super()._cleanup_on_exit()
