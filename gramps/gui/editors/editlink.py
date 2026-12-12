#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010  Doug Blank <doug.blank@gmail.com>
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
import logging
import re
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
from ..managedwindow import ManagedWindow
from ..display import display_help
from ..glade import Glade
from ..dialog import ErrorDialog
from gramps.gen.errors import HandleError
from gramps.gen.simple import SimpleAccess
from gramps.gen.const import URL_MANUAL_SECT2

LOG = logging.getLogger(__name__)

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------

WIKI_HELP_PAGE = URL_MANUAL_SECT2
WIKI_HELP_SEC = _("Link_Editor", "manual")

WEB, EVENT, FAMILY, MEDIA, NOTE, PERSON, PLACE, REPOSITORY, SOURCE, CITATION = list(
    range(10)
)
OBJECT_MAP = {
    EVENT: "Event",
    FAMILY: "Family",
    MEDIA: "Media",
    NOTE: "Note",
    PERSON: "Person",
    PLACE: "Place",
    REPOSITORY: "Repository",
    SOURCE: "Source",
    CITATION: "Citation",
}


# -------------------------------------------------------------------------
#
# EditLink class
#
# -------------------------------------------------------------------------
class EditLink(ManagedWindow):
    def __init__(
        self,
        dbstate: Any,
        uistate: Any,
        track: list[int],
        url: str,
        callback: Callable[[str], bool | None],
    ) -> None:
        """Open a detached link draft using the original callback contract."""
        self.url = url or ""
        self.dbstate = dbstate
        self.db = dbstate.db
        self._db_path = self.db.get_dbname()
        self.simple_access: SimpleAccess | None = SimpleAccess(self.db)
        self.callback: Callable[[str], bool | None] | None = callback
        self._retired = False
        self._publishing = False
        self._publication_uncertain = False
        self._drafts: dict[int, str] = {}
        self._draft_type = WEB
        self._revision = 0
        self._setting_fields = False

        ManagedWindow.__init__(self, uistate, track, self, modal=True)

        self._local_init()
        self._connect_signals()
        self.show()

    def _local_init(self) -> None:
        """Build native fields without replacing the recorded target."""
        self.top = Glade()
        self.set_window(
            self.top.toplevel, self.top.get_object("title"), _("Link Editor")
        )
        self.setup_configs("interface.editlink", 600, 160)

        self.uri_list = self.top.get_object("link_type")
        for text in [
            _("Internet Address"),  # 0 this order range above
            _("Event"),  # 1
            _("Family"),  # 2
            _("Media"),  # 3
            _("Note"),  # 4
            _("Person"),  # 5
            _("Place"),  # 6
            _("Repository"),  # 7
            _("Source"),  # 8
            _("Citation"),  # 9
        ]:
            self.uri_list.append_text(text)
        self.pick_item = self.top.get_object("button1")
        self.new_button = self.top.get_object("new")
        self.edit_button = self.top.get_object("edit")
        self.selected = self.top.get_object("label1")
        self.url_link = self.top.get_object("entry1")
        self.selected.set_selectable(True)
        self.selected.set_line_wrap(True)
        self.uri_list.set_can_focus(True)
        self.top.get_object("label591").set_mnemonic_widget(self.uri_list)
        self.pick_item.get_accessible().set_name(_("Choose link target"))
        self.uri_list.get_accessible().set_name(_("Link type"))
        self.url_link.get_accessible().set_name(_("Link address"))
        object_class = (
            self.url[9:].split("/", 1)[0] if self.url.startswith("gramps://") else ""
        )
        self._draft_type = next(
            (key for key, value in OBJECT_MAP.items() if value == object_class), WEB
        )
        self._drafts[self._draft_type] = self.url
        self.uri_list.set_active(self._draft_type)
        self.url_link.set_text(self.url)
        self.uri_list.connect("changed", self.cb_type_changed)
        self.pick_item.connect("clicked", self.cb_pick_one)
        self.new_button.connect("clicked", self.cb_new)
        self.edit_button.connect("clicked", self.cb_edit_one)
        self.url_link.connect("changed", self.cb_address_changed)
        self.window.connect("destroy", self.cb_retire)

    @staticmethod
    def _parse_uri(uri: str) -> tuple[str, str, str] | None:
        """Parse only supported native record addresses without losing raw text."""
        if not uri.startswith("gramps://"):
            return None
        parts = uri[9:].split("/", 2)
        if len(parts) != 3:
            return None
        object_class, prop, value = parts
        if (
            object_class not in OBJECT_MAP.values()
            or prop not in ("handle", "gramps_id")
            or not value
        ):
            return None
        return object_class, prop, value

    def _owner_current(self) -> bool:
        """Require the original writable tree and any captured caller guard."""
        if (
            self._retired
            or self._publication_uncertain
            or self.dbstate.db is not self.db
        ):
            return False
        if (
            not self.db.is_open()
            or self.db.readonly
            or self.db.get_dbname() != self._db_path
        ):
            return False
        guard = getattr(self.callback, "is_current", None)
        return guard is None or guard()

    def _target(self, uri: str) -> Any:
        """Resolve a supported target in the original tree only."""
        parsed = self._parse_uri(uri)
        if parsed is None or not self._owner_current():
            return None
        object_class, prop, value = parsed
        try:
            return self.db.method("get_%s_from_%s", object_class, prop)(value)
        except HandleError:
            return None

    def cb_address_changed(self, widget: Gtk.Entry) -> None:
        """Keep the current type's unpublished address and callback generation."""
        if self._retired or self._setting_fields:
            return
        self._drafts[self._draft_type] = self.get_uri()
        self._revision += 1
        self.update_ui()

    def update_ui(self, widget: Any = None) -> None:
        """Explain retained targets and enable actions for the current draft."""
        if self._retired:
            return
        current = self._owner_current() and not self._publishing
        uri = self.get_uri()
        internal = self._draft_type != WEB
        target = None
        message = ""
        valid = False
        if not current:
            message = _(
                "The original note or tree is no longer available for this change. "
                "Close this draft and reopen the link from the current note."
            )
        elif uri.startswith("gramps://"):
            parsed = self._parse_uri(uri)
            if parsed is None or parsed[0] != OBJECT_MAP.get(self._draft_type):
                message = _(
                    "The recorded link is malformed or unsupported. Its address "
                    "is retained; choose a replacement target or address."
                )
            else:
                try:
                    target = self._target(uri)
                    if target is not None:
                        if self.simple_access is None:
                            return
                        message = self.simple_access.display(*parsed)
                        valid = True
                    else:
                        message = _(
                            "The recorded target is unavailable in this tree. Its "
                            "address is retained; choose a replacement target."
                        )
                except Exception:
                    LOG.exception("Unable to read link target")
                    message = _(
                        "The link target could not be read. The address is "
                        "retained; review it before saving."
                    )
        elif not internal:
            valid = bool(re.match(r"(\w{3,}://\w+|mailto:\w+)", uri))
            if not valid:
                message = _("Enter an Internet address or choose a record target.")
        else:
            message = _("Choose a record to link to.")
        self.selected.set_text(message)
        self.url_link.set_sensitive(current)
        self.url_link.set_editable(not internal)
        self.uri_list.set_sensitive(current)
        self.pick_item.set_sensitive(current and internal)
        self.new_button.set_sensitive(current and internal)
        self.edit_button.set_sensitive(current and target is not None)
        self.ok_button.set_sensitive(current and valid)

    def _token(self) -> tuple[int, int, str]:
        """Capture the exact target draft for a delayed native callback."""
        return self._draft_type, self._revision, self.get_uri()

    def _token_current(self, token: tuple[int, int, str]) -> bool:
        """Reject results after retirement, tree change or any draft change."""
        return self._owner_current() and token == self._token()

    def _accept_target(self, obj: Any, token: tuple[int, int, str]) -> None:
        """Stage a picker or newly saved record only for its original draft."""
        if not self._token_current(token) or obj is None:
            return
        object_class = OBJECT_MAP.get(token[0])
        if obj.__class__.__name__ != object_class or not obj.handle:
            return
        uri = "gramps://%s/handle/%s" % (object_class, obj.handle)
        if self._target(uri) is not None and self._token_current(token):
            self.url_link.set_text(uri)

    def cb_new(self, widget: Gtk.Button) -> None:
        """Open a native new-record editor with guarded target staging."""
        from ..editors import EditObject

        if not self._owner_current() or self._draft_type not in OBJECT_MAP:
            self.update_ui()
            return
        token = self._token()
        EditObject(
            self.dbstate,
            self.uistate,
            self.track,
            OBJECT_MAP[self._draft_type],
            callback=lambda obj: self._accept_target(obj, token),
        )

    def cb_edit_one(self, widget: Gtk.Button) -> None:
        """Edit the current saved target without replacing another draft."""
        from ..editors import EditObject

        if not self._owner_current():
            self.update_ui()
            return
        token = self._token()
        parsed = self._parse_uri(token[2])
        if parsed is not None and self._target(token[2]) is not None:
            EditObject(
                self.dbstate,
                self.uistate,
                self.track,
                *parsed,
                callback=lambda obj: (
                    self.update_ui() if self._token_current(token) else None
                ),
            )

    def cb_pick_one(self, widget: Gtk.Button) -> None:
        """Return a native picker result only to the captured target draft."""
        from ..selectors import SelectorFactory

        if not self._owner_current() or self._draft_type not in OBJECT_MAP:
            self.update_ui()
            return
        token = self._token()
        object_class = OBJECT_MAP[self._draft_type]
        Select = SelectorFactory(object_class)
        default = None
        target = self._target(token[2])
        if target is not None:
            default = target.handle
        d = Select(self.dbstate, self.uistate, self.track, default=default)
        result = d.run()
        self._accept_target(result, token)

    def cb_type_changed(self, widget: Gtk.ComboBoxText) -> None:
        """Restore each type's draft, seeding an active record only once."""
        if not self._owner_current():
            self.update_ui()
            return
        selected_type = widget.get_active()
        if selected_type not in (WEB, *OBJECT_MAP):
            return
        self._drafts[self._draft_type] = self.get_uri()
        self._draft_type = selected_type
        self._revision += 1
        if selected_type not in self._drafts:
            uri = "https://" if selected_type == WEB else ""
            if selected_type in OBJECT_MAP:
                object_class = OBJECT_MAP[selected_type]
                handle = self.uistate.get_active(object_class)
                if handle:
                    uri = "gramps://%s/handle/%s" % (object_class, handle)
            self._drafts[selected_type] = uri
        self._setting_fields = True
        try:
            self.url_link.set_text(self._drafts[selected_type])
        finally:
            self._setting_fields = False
        self.update_ui()

    def get_uri(self) -> str:
        """Return the literal current draft address."""
        return self.url_link.get_text()

    def _connect_signals(self) -> None:
        """Connect the existing Save, Cancel and Help controls."""
        self.define_cancel_button(self.top.get_object("button125"))
        self.ok_button = self.top.get_object("button124")
        self.define_ok_button(self.ok_button, self.cb_save)
        self.define_help_button(
            self.top.get_object("button130"), WIKI_HELP_PAGE, WIKI_HELP_SEC
        )
        self.update_ui(self.url_link)

    def build_menu_names(self, obj: Any) -> tuple[str, str]:
        """Return the native managed-window labels."""
        etitle = _("Link Editor")
        return (etitle, etitle)

    def define_ok_button(self, button: Gtk.Button, function: Callable) -> None:
        """Connect acceptance without closing rejected drafts."""
        button.connect("clicked", function)

    def cb_save(self, widget: Gtk.Button) -> None:
        """Publish once after fresh owner and target checks."""
        if self._publishing or not self._owner_current():
            self.update_ui()
            return
        self.update_ui()
        if not self.ok_button.get_sensitive():
            return
        token = self._token()
        if not self._token_current(token) or self.callback is None:
            return
        self._publishing = True
        try:
            accepted = self.callback(token[2])
        except Exception:
            LOG.exception("Link acceptance completion is unconfirmed")
            self._publication_uncertain = True
            ErrorDialog(
                _("Link change completion is unconfirmed"),
                _(
                    "Close this draft and inspect the note and its Undo history "
                    "before opening another link edit. This change will not be repeated."
                ),
                parent=self.window,
            )
            return
        finally:
            self._publishing = False
            self.update_ui()
        if accepted is not False:
            self.close()

    def cb_retire(self, *args: Any) -> None:
        """Release callbacks, captured note content and target drafts on close."""
        if self._retired:
            return
        self._retired = True
        retire = getattr(self.callback, "retire", None)
        if retire is not None:
            retire()
        self.callback = None
        self._drafts.clear()
        self.url = ""
        self.simple_access = None

    def clean_up(self) -> None:
        """Retire before releasing the managed window's references."""
        self.cb_retire()
        super().clean_up()

    def define_cancel_button(self, button: Gtk.Button) -> None:
        """Connect native cancellation without publishing the draft."""
        button.connect("clicked", self.close)

    def define_help_button(
        self, button: Gtk.Button, webpage: str = "", section: str = ""
    ) -> None:
        """Open the existing native Link Editor help."""
        button.connect("clicked", lambda x: display_help(webpage, section))
