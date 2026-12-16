#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Review and explicitly publish one saved branch to GEDBAS."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from __future__ import annotations

from threading import Event, Thread
from typing import TYPE_CHECKING, Any
from weakref import ref

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Atk", "1.0")
from gi.repository import Atk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.dbstate import DbState
from gramps.gen.errors import ValidationError
from gramps.gen.utils.gedbas import (
    GedbasFile,
    GedbasPreview,
    GedbasUpload,
    account_id,
    gedbas_files,
    publish_gedbas,
)
from gramps.gui.recordcontrols import (
    _WORKERS,
    _actions,
    _button,
    _check,
    _clear,
    _combo,
    _focus_result,
    _label,
    _link,
)

if TYPE_CHECKING:
    from gramps.gui.displaystate import DisplayState

_ = glocale.translation.gettext


def _field(box: Gtk.Box, title: str, maximum: int) -> Gtk.Entry:
    """Keep the full field label available without relying on a placeholder."""
    entry = Gtk.Entry()
    entry.set_width_chars(12)
    entry.set_max_length(maximum)
    entry.set_size_request(-1, 44)
    entry.get_accessible().set_name(title)
    caption = _label(title)
    caption.set_mnemonic_widget(entry)
    box.pack_start(caption, False, False, 0)
    box.pack_start(entry, False, False, 0)
    return entry


# -------------------------------------------------------------------------
# GedbasPanel
# -------------------------------------------------------------------------
class GedbasPanel(Gtk.Box):
    """Do not read a tree, contact a provider or save a key on selection."""

    def __init__(self, dbstate: DbState, uistate: DisplayState) -> None:
        """Separate local preview from a key-only listing and a single publication."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dbstate, self.uistate = dbstate, uistate
        self.pending: Event | None = None
        self.closed = False
        self.files: dict[str, GedbasFile] = {}
        self.preview: GedbasPreview | None = None
        self.pack_start(_label(_("Publish a branch online"), True), False, False, 0)
        self.pack_start(
            _label(
                _(
                    "GEDBAS is public. Include the selected person and up to six generations of birth parents in their main families. Only public names with a public death dated before this year qualify. Only names, public birth and death years and birth links are included."
                )
            ),
            False,
            False,
            0,
        )
        self.form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.form, False, False, 0)
        self.key = _field(self.form, _("GEDBAS API key · not saved"), 37)
        self.key.set_visibility(False)
        self.key.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.key.get_accessible().set_description(
            _("Enter the UUID from GEDBAS. This key is cleared after each request.")
        )
        self.key.connect("changed", self.cb_key)
        self.form.pack_start(
            _label(
                _(
                    "Loading files sends only the key. Enter it again to replace an online file. Choose a new publication to avoid replacing anything."
                )
            ),
            False,
            False,
            0,
        )
        actions = _actions()
        actions.add(_button(_("Load my files"), self.cb_load))
        actions.add(
            _link("https://gedbas.genealogy.net/user/apiKeys", _("Get key on GEDBAS"))
        )
        self.form.pack_start(actions, False, False, 0)
        self.destination = _combo(_("GEDBAS destination"))
        self.form.pack_start(self.destination, False, False, 0)
        self.show_files(())
        self.target_info = _label("")
        self.form.pack_start(self.target_info, False, False, 0)
        self.title = _field(self.form, _("Public title"), 257)
        self.title.get_accessible().set_description(
            _("This title is visible to people who find the GEDBAS file.")
        )
        self.description = _field(self.form, _("Public description"), 2049)
        self.description.get_accessible().set_description(
            _("Include only information you have permission to make public.")
        )
        self.depth = Gtk.SpinButton.new_with_range(0, 6, 1)
        self.depth.set_numeric(True)
        self.depth.set_value(2)
        self.depth.set_size_request(-1, 44)
        caption = _label(_("Generations of parents"))
        caption.set_mnemonic_widget(self.depth)
        self.depth.get_accessible().set_name(caption.get_text())
        self.form.pack_start(caption, False, False, 0)
        self.form.pack_start(self.depth, False, False, 0)
        self.download = _check(_("Allow others to download the whole GEDCOM file"))
        self.form.pack_start(self.download, False, False, 0)
        self.prepare = _button(_("Preview publication"), self.cb_prepare)
        self.form.pack_start(self.prepare, False, False, 0)
        self.status = _label("")
        self.status.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.pack_start(self.status, False, False, 0)
        self.review = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.pack_start(self.review, False, False, 0)
        self.pack_start(
            _button(_("Clear publication details"), self.cb_reset), False, False, 0
        )
        self.destination.connect("changed", self.cb_destination)
        for entry in (self.title, self.description, self.depth):
            entry.connect("changed", self.cb_edit)
        self.download.connect("toggled", self.cb_edit)
        self.history = uistate.get_history("Person")
        self.subscription = (
            self.history.connect("active-changed", self.cb_reset)
            if self.history
            else None
        )
        self.signals = [
            dbstate.connect(signal, self.cb_reset)
            for signal in ("database-changed", "no-database")
        ]
        self.connect("unmap", self.cb_reset)
        self.connect("destroy", self.cb_destroy)

    def show_files(self, files: tuple[GedbasFile, ...]) -> None:
        """Never choose an existing file automatically, even when there is only one."""
        self.files = {
            str(item.number): item for item in files if item.status == "ONLINE"
        }
        self.destination.remove_all()
        self.destination.append("new", _("New publication"))
        for number, item in self.files.items():
            self.destination.append(
                number,
                _("Replace %(id)s · %(title)s") % {"id": number, "title": item.title},
            )
        self.destination.set_active_id("new")

    def cb_destination(self, combo: Gtk.ComboBoxText) -> None:
        """Expose the full title, revision and current record counts outside the combo."""
        self.cb_edit()
        self.download.set_active(False)
        target = self.files.get(combo.get_active_id() or "")
        self.target_info.set_text(
            _(
                "File %(id)d · %(title)s\n%(description)s\nUpdated %(date)s · People: %(people)d · Families: %(families)d"
            )
            % {
                "id": target.number,
                "title": target.title,
                "description": target.description,
                "date": target.updated,
                "people": target.people,
                "families": target.families,
            }
            if target
            else ""
        )
        self.title.set_text(target.title if target else "")
        self.description.set_text(target.description if target else "")

    def cb_key(self, entry: Gtk.Entry) -> None:
        """Never carry consent from one account to another."""
        if self.preview:
            self.consent.set_active(False)
            self.cb_ready()

    def cb_edit(self, *args: Any) -> None:
        """Invalidate authorisation on every metadata, scope or permission change."""
        if self.preview:
            self.preview = None
            _clear(self.review)
            self.status.set_text(_("Details changed. Prepare a new preview."))

    def cb_reset(self, *args: Any) -> None:
        """Retire entered data and pending replies without promising remote rollback."""
        if self.closed:
            return
        pending = self.pending
        if pending:
            pending.set()
        self.pending = None
        self.cb_edit()
        self.key.set_text("")
        self.show_files(())
        self.depth.set_value(2)
        self.form.set_sensitive(True)
        self.status.set_text(
            _("Reply discarded. Clearing cannot undo a request already sent.")
            if pending
            else ""
        )

    def cb_destroy(self, widget: Gtk.Widget) -> None:
        """Drop the key and prevent delivery to a later service card."""
        self.cb_reset()
        self.closed = True
        if self.history and self.subscription is not None:
            self.history.disconnect(self.subscription)
        for signal in self.signals:
            self.dbstate.disconnect(signal)

    def capture(self) -> GedbasPreview:
        """Read saved data and exact visible options on the GTK thread only."""
        choice = self.destination.get_active_id() or ""
        if choice != "new" and choice not in self.files:
            raise ValidationError(_("Choose a GEDBAS destination."))
        return GedbasPreview.capture(
            self.dbstate.db,
            self.uistate.get_active("Person") or None,
            self.depth.get_value_as_int(),
            self.title.get_text(),
            self.description.get_text(),
            self.download.get_active(),
            self.files.get(choice),
        )

    def cb_prepare(self, button: Gtk.Button) -> None:
        """Show every outgoing GEDCOM line and publication setting before consent."""
        if self.pending or self.closed:
            return
        self.depth.update()
        self.cb_edit()
        try:
            preview = self.capture()
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        except Exception:
            self.status.set_text(
                _("Could not prepare the selected branch. Nothing was sent.")
            )
            return
        upload = preview.upload
        self.status.set_text(_("Local preview only. No branch has been sent."))
        self.review.pack_start(
            _label(
                _(
                    "Title: %(title)s\nDescription: %(description)s\nPeople: %(people)d · Families: %(families)d"
                )
                % {
                    "title": upload.title,
                    "description": upload.description,
                    "people": upload.text.count(" INDI\n"),
                    "families": upload.text.count(" FAM\n"),
                }
            ),
            False,
            False,
            0,
        )
        self.review.pack_start(
            _label(
                _("Whole-file downloads allowed.")
                if upload.downloadable
                else _("Records are public even with whole-file downloads off.")
            ),
            False,
            False,
            0,
        )
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_accepts_tab(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(upload.text)
        view.get_accessible().set_name(_("Exact GEDCOM for GEDBAS"))
        scrolling = Gtk.ScrolledWindow()
        scrolling.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolling.set_min_content_height(180)
        scrolling.add(view)
        self.review.pack_start(scrolling, False, False, 0)
        self.confirmation = None
        if upload.target:
            self.review.pack_start(
                _label(
                    _(
                        "This replaces the entire online file, not just this branch. Other records and details can be lost. Back up the online file first. Gramps cannot undo this or prevent simultaneous website edits."
                    )
                ),
                False,
                False,
                0,
            )
            self.confirmation = _field(
                self.review,
                _("To replace file %d, type its number") % upload.target.number,
                20,
            )
            self.confirmation.connect("changed", self.cb_ready)
        self.consent = _check(
            _(
                "I reviewed this branch and have permission to publish it publicly on GEDBAS."
            )
        )
        self.review.pack_start(self.consent, False, False, 0)
        self.requirement = _label("")
        self.requirement.get_accessible().set_role(Atk.Role.STATUSBAR)
        self.review.pack_start(self.requirement, False, False, 0)
        self.send = _button(
            (
                _("Replace file %d") % upload.target.number
                if upload.target
                else _("Publish new file")
            ),
            self.cb_send,
            preview,
        )
        self.review.pack_start(self.send, False, False, 0)
        self.consent.connect("toggled", self.cb_ready)
        self.preview = preview
        self.cb_ready()
        self.review.show_all()
        _focus_result(view)

    def cb_ready(self, *args: Any) -> None:
        """Make consent and exact destination confirmation necessary, not advisory."""
        if self.preview is None:
            return
        target = self.preview.upload.target
        try:
            owner = account_id(self.key.get_text())
        except ValidationError as failure:
            self.requirement.set_text(str(failure))
            self.send.set_sensitive(False)
            return
        requirement = ""
        if target and owner != target.owner:
            requirement = _(
                "Use the same key that loaded this file or load your files again."
            )
        elif target and (
            not self.confirmation or self.confirmation.get_text() != str(target.number)
        ):
            requirement = (
                _("Confirm file number %d exactly before replacing it.") % target.number
            )
        self.requirement.set_text(requirement)
        self.send.set_sensitive(not requirement and self.consent.get_active())

    def cb_load(self, button: Gtk.Button) -> None:
        """List owned files only after an explicit request; never attach the preview."""
        if self.pending or self.closed:
            return
        key = self.key.get_text()
        try:
            account_id(key)
        except ValidationError as failure:
            self.status.set_text(str(failure))
            return
        self.cb_reset()
        self.start(key)

    def cb_send(self, button: Gtk.Button, preview: GedbasPreview) -> None:
        """Consume permission once and re-list the selected target before replacing it."""
        if (
            self.closed
            or self.pending
            or self.preview is not preview
            or button is not self.send
            or not self.consent.get_active()
            or not button.get_sensitive()
        ):
            return
        key = self.key.get_text()
        confirmed = self.confirmation.get_text() if self.confirmation else ""
        self.cb_edit()
        self.key.set_text("")
        if preview.upload.target:
            self.start(key, recheck=(preview, confirmed))
        else:
            self.authorise(preview, confirmed, key, ())

    def authorise(
        self,
        preview: GedbasPreview,
        confirmed: str,
        key: str,
        files: tuple[GedbasFile, ...],
    ) -> None:
        """Re-read the projection after networking and before dispatching the write."""
        try:
            upload = preview.approve(self.capture(), key, confirmed, files)
        except Exception:
            self.cb_reset()
            self.status.set_text(
                _(
                    "The account, branch or online file could not be verified. Nothing was published. Start again."
                )
            )
            return
        self.start(key, upload=upload)

    def start(
        self,
        key: str,
        *,
        recheck: tuple[GedbasPreview, str] | None = None,
        upload: GedbasUpload | None = None,
    ) -> None:
        """Use a bounded worker without reading GTK or database objects off-thread."""
        if not _WORKERS.acquire(blocking=False):
            self.status.set_text(
                _(
                    "Another lookup is finishing. Nothing was published. Try again shortly."
                )
            )
            return
        token = self.pending = Event()
        self.form.set_sensitive(False)
        self.status.set_text(
            _("Publishing once. A sent request cannot be recalled.")
            if upload
            else _("Checking your GEDBAS files. No branch data is being sent.")
        )
        owner = ref(self)

        def cb_result(
            files: tuple[GedbasFile, ...], number: int | None, error: str
        ) -> bool:
            """Deliver only to the originating panel; never infer a new file number."""
            panel = owner()
            if not panel or token is not panel.pending or token.is_set():
                return False
            panel.pending = None
            panel.form.set_sensitive(True)
            if error:
                panel.cb_reset()
                panel.status.set_text(error)
            elif upload:
                panel.cb_reset()
                panel.status.set_text(
                    _("GEDBAS accepted file %d. Check it on the website.") % number
                    if number
                    else _(
                        "GEDBAS accepted the new file without returning a number. Load your files to check it."
                    )
                )
            elif recheck:
                panel.authorise(*recheck, key, files)
            else:
                panel.show_files(files)
                panel.status.set_text(
                    _(
                        "Choose an online file to replace or keep New publication. Re-enter the key before publishing."
                    )
                    if panel.files
                    else _("No online files are available to replace.")
                )
                _focus_result(panel.destination)
            return False

        def submit() -> None:
            """Discard error bodies and release the worker even on transport failure."""
            files: tuple[GedbasFile, ...] = ()
            number = None
            error = ""
            try:
                if upload:
                    number = publish_gedbas(key, upload, token)
                else:
                    files = gedbas_files(key, token)
            except ValidationError as failure:
                error = str(failure)
            except Exception:
                error = (
                    _("Check GEDBAS before trying again. No retry was made.")
                    if upload
                    else _("Could not load GEDBAS files. Nothing was published.")
                )
            finally:
                _WORKERS.release()
            if not token.is_set():
                GLib.idle_add(cb_result, files, number, error)

        try:
            Thread(target=submit, daemon=True).start()
        except RuntimeError:
            _WORKERS.release()
            self.cb_reset()
            self.status.set_text(_("The GEDBAS request could not start."))
