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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Native export review without replacing exporter or option contracts."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import os
from collections.abc import Generator, Iterator
from typing import Any
from urllib.parse import urlsplit

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import GLib, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.file import media_path_full
from ._exportoptions import WriterOptionBox

_ = glocale.translation.gettext
ngettext = glocale.translation.ngettext


def text_label(text: str, style: str = "") -> Gtk.Label:
    """Create accessible plain text that wraps within the available width."""
    label = Gtk.Label(label=text, xalign=0, yalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(65)
    label.set_selectable(True)
    if style:
        label.get_style_context().add_class(style)
        label.set_selectable(False)
    return label


def format_guidance(module: str, exchange: bool = False) -> tuple[str, str]:
    """Describe built-in format limits, never infer capabilities by extension."""
    if module.startswith("gramps.plugins.export."):
        module = module.removeprefix("gramps.plugins.export.")
    if exchange:
        return (
            _("Review before sharing"),
            _(
                "A service copy is not a backup. Check the records and use a new filename. No file is sent automatically."
            )
            + " "
            + (
                _(
                    "Only the .ged file is for exchange. It has no media links. Keep the recovery folder private."
                )
                if module == "exportgedcom"
                else _(
                    "XML retains relative media links but excludes the media base directory, bookmarks and name grouping preferences."
                )
            ),
        )
    if module == "exportpkg":
        return (
            _("Native recovery with media"),
            _(
                "The native media package stores the selected native records and readable "
                "media files. Missing or unreadable media remain external links. "
                "Filters can exclude records; a successful export alone does not "
                "verify a complete backup or a restore."
            ),
        )
    if module == "exportxml":
        return (
            _("Native records with external media"),
            _(
                "native XML (.gramps) stores the selected native records and media links. "
                "It does not include media file contents. Keep those files with "
                "your backup, or choose native XML (.gramps) Package to include readable media."
            ),
        )
    if module == "exportgedcom":
        return (
            _("Exchange with another genealogy program"),
            _(
                "GEDCOM cannot represent all Gramps fields and features. Each "
                "export includes a companion folder with verified media copies "
                "and restore.gpkg for the same selected native records. Keep "
                "the folder beside the GEDCOM. Missing or remote media must be "
                "stored locally first. Filtered exports of trees with DNA records "
                "are unavailable until native DNA filtering is supported. "
                "A successful export does not verify a restore."
            ),
        )
    return (
        _("Format-specific export"),
        _(
            "The exporter determines which fields and files are written. "
            "Review its description and all options. This export is not a "
            "verified native recovery backup."
        ),
    )


def media_availability(path: str) -> str:
    """Inspect local readability only; never fetch a remote media URL."""
    if urlsplit(path).scheme.lower() in ("http", "https", "ftp", "sftp"):
        return "remote"
    try:
        with open(path, "rb") as stream:
            stream.read(1)
        return "readable"
    except (OSError, ValueError):
        return "unavailable"


# -------------------------------------------------------------------------
# ExportReview
# -------------------------------------------------------------------------
class ExportReview(Gtk.ScrolledWindow):
    """Show scope, format limits and an explicitly requested media check."""

    def __init__(self, assistant: Any) -> None:
        """Build a scrollable review using the established workspace styles."""
        super().__init__()
        self.assistant = assistant
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self.content.set_border_width(20)
        self.content.get_style_context().add_class("gramps-export-review")
        self.add(self.content)
        self.source_id = 0
        self.check_database: Any = None
        self.handles: Iterator[Any] = iter(())
        self.counts: dict[str, int] = {}
        self.connect("destroy", self.cb_destroy)

    def cb_destroy(self, _widget: Gtk.Widget) -> None:
        """Cancel outstanding idle work before releasing the database proxy."""
        if self.source_id:
            GLib.source_remove(self.source_id)
            self.source_id = 0
        self.check_database = None

    def refresh(self, destination: str | None = None) -> None:
        """Read options without parsing them, applying filters or exporting."""
        self.cb_destroy(self)
        for child in self.content.get_children():
            self.content.remove(child)
            child.destroy()
        plugin = self.assistant.map_exporters[
            self.assistant.get_selected_format_index()
        ]
        self.module = plugin.get_module_name()
        title, guidance = format_guidance(
            self.module,
            getattr(self.assistant.option_box_instance, "exchange", False) is True,
        )
        self.content.add(text_label(_("Review your export"), "gramps-workspace-title"))
        self.content.add(
            text_label(plugin.get_name().replace("_", ""), "gramps-person-section")
        )
        self.content.add(text_label(plugin.get_description()))
        card = self.card(title)
        card.add(text_label(guidance))
        options = self.assistant.option_box_instance
        summary = getattr(options, "get_review_summary", None)
        scope = self.card(_("Scope and privacy · processing order"))
        if callable(summary):
            try:
                rows = summary()
                for index, (name, value) in enumerate(rows, 1):
                    scope.add(text_label("%d. %s: %s" % (index, name, value)))
            except Exception:
                scope.add(
                    text_label(
                        _(
                            "The option summary is unavailable. Review the original options page."
                        )
                    )
                )
        elif options is None:
            scope.add(
                text_label(
                    _(
                        "This exporter has no options page. Its format determines the output."
                    )
                )
            )
        else:
            scope.add(
                text_label(
                    _("Review all settings on the exporter's original options page.")
                )
            )
        if options is not None and type(options).__module__ not in (
            "gramps.gui.plug.export._exportoptions",
            "gramps.plugins.export.exportcsv",
            "exportcsv",
            "gramps.plugins.export.exportgedcom",
            "exportgedcom",
        ):
            scope.add(
                text_label(
                    _("Additional add-on options may not appear in this summary.")
                )
            )
        if destination is not None:
            self.card(_("Destination")).add(
                text_label(destination or _("Managed by the exporter"))
            )
        media = self.card(_("Selected records and media"))
        self.check_button = Gtk.Button(label=_("Check selected records and media"))
        self.check_button.connect("clicked", self.cb_check)
        media.add(self.check_button)
        self.check_result = text_label(
            _(
                "Not checked. This reads selected records and local media files; it does not create an export."
            )
        )
        media.add(self.check_result)
        self.details = Gtk.Expander(label=_("Media needing attention"))
        self.detail_text = text_label("")
        self.details.add(self.detail_text)
        media.add(self.details)
        self.details.set_no_show_all(True)
        self.details.hide()
        known = self.module.removeprefix("gramps.plugins.export.") in (
            "exportgedcom",
            "exportxml",
            "exportpkg",
            "exportcsv",
            "exportvcalendar",
            "exportftree",
            "exportgw",
        )
        self.check_button.set_sensitive(known and isinstance(options, WriterOptionBox))
        if not self.check_button.get_sensitive():
            self.check_result.set_text(
                _(
                    "Selected records and media have not been checked here. Review any options or preview the exporter provides."
                )
            )
        self.show_all()

    def card(self, title: str) -> Gtk.Box:
        """Append a workspace card with a visible section heading."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        card.get_style_context().add_class("gramps-person-card")
        card.add(text_label(title, "gramps-person-section"))
        self.content.add(card)
        return card

    def cb_check(self, _button: Gtk.Button) -> None:
        """Calculate the chosen input scope only after an explicit action."""
        if self.source_id:
            self.cb_stop_check(self.check_button)
            return
        options = self.assistant.option_box_instance
        self.check_button.set_sensitive(False)
        self.assistant.set_page_complete(self, False)
        self.details.hide()
        self.check_result.set_text(_("Checking selected records and local media…"))
        self.problems: list[str] = []
        self.counts = {"readable": 0, "remote": 0, "unavailable": 0}
        try:
            options.parse_options()
            self.check_database = options.get_filtered_database(
                self.assistant.dbstate.db
            )
            kinds = (
                ("people", _("People")),
                ("families", _("Families")),
                ("events", _("Events")),
                ("places", _("Places")),
                ("sources", _("Sources")),
                ("citations", _("Citations")),
                ("repositories", _("Repositories")),
                ("media", _("Media")),
                ("notes", _("Notes")),
                ("tags", _("Tags")),
                ("dnatests", _("DNA tests")),
                ("dnamatches", _("DNA matches")),
            )
            counts = []
            for kind, title in kinds:
                try:
                    count = getattr(self.check_database, "get_number_of_" + kind)()
                    value = str(count)
                except (AttributeError, NotImplementedError):
                    value = _("Unavailable for this selection")
                counts.append("%s: %s" % (title, value))
            self.record_counts = " · ".join(counts)
            self.handles = iter(self.check_database.iter_media_handles())
            self.check_button.set_label(_("Stop check"))
            self.check_button.set_sensitive(True)
            self.source_id = GLib.idle_add(self.cb_check_batch)
        except Exception:
            self.check_result.set_text(
                _(
                    "The selected records could not be checked. Review the original options and preview before exporting."
                )
            )
            self.check_button.set_label(_("Check selected records and media"))
            self.check_button.set_sensitive(True)
            self.check_database = None
            self.assistant.set_page_complete(self, True)

    def cb_stop_check(self, _button: Gtk.Button) -> None:
        """Discard an incomplete scan and restore explicit export navigation."""
        if not self.source_id:
            return
        GLib.source_remove(self.source_id)
        self.source_id = 0
        self.check_database = None
        self.handles = iter(())
        self.counts = {"readable": 0, "remote": 0, "unavailable": 0}
        self.problems = []
        self.check_button.set_label(_("Check selected records and media"))
        self.check_button.set_sensitive(True)
        self.details.hide()
        self.detail_text.set_text("")
        self.check_result.set_text(
            _("Check stopped. No complete media result is available.")
        )
        self.assistant.set_page_complete(self, True)

    def cb_check_batch(self) -> bool:
        """Check bounded batches and yield to native navigation between them."""
        try:
            for _index in range(16):
                handle = next(self.handles, None)
                if handle is None:
                    self.finish_check()
                    return False
                media = self.check_database.get_media_from_handle(handle)
                path = media_path_full(self.check_database, media.get_path())
                result = media_availability(path)
                self.counts[result] += 1
                if result != "readable":
                    state = (
                        _("Remote; not fetched")
                        if result == "remote"
                        else _("Missing or unreadable")
                    )
                    self.problems.append(
                        "%s · %s · %s" % (media.get_gramps_id(), state, path)
                    )
        except Exception:
            self.check_result.set_text(
                _(
                    "The media check stopped before completion. No complete media result is available."
                )
            )
            self.source_id = 0
            self.check_database = None
            self.handles = iter(())
            self.counts = {"readable": 0, "remote": 0, "unavailable": 0}
            self.problems = []
            self.check_button.set_label(_("Check selected records and media"))
            self.check_button.set_sensitive(True)
            self.assistant.set_page_complete(self, True)
            return False
        processed = sum(self.counts.values())
        self.check_result.set_text(
            ngettext(
                "Processed %(count)d media record; check still running.",
                "Processed %(count)d media records; check still running.",
                processed,
            )
            % {"count": processed}
        )
        return True

    def finish_check(self) -> None:
        """Present observed input coverage without promising exported fidelity."""
        self.source_id = 0
        self.check_database = None
        self.check_button.set_sensitive(True)
        self.check_button.set_label(_("Check selected records and media"))
        self.assistant.set_page_complete(self, True)
        self.check_result.set_text(
            _("Selected input records (the format may omit fields):")
            + "\n"
            + self.record_counts
            + "\n\n"
            + _(
                "Readable media: %(readable)d · Missing or unreadable: %(unavailable)d · Remote, not fetched: %(remote)d"
            )
            % self.counts
            + "\n"
            + _(
                "This is a check of current inputs, not a verification of the exported file or a restore."
            )
        )
        self.detail_text.set_text("\n".join(self.problems))
        if self.problems:
            self.details.show_all()


# -------------------------------------------------------------------------
# CompanionFileCheck
# -------------------------------------------------------------------------
class CompanionFileCheck(Gtk.Box):
    """Offer a cancellable integrity check for a completed GEDCOM export."""

    def __init__(self) -> None:
        """Create selectable status and explicit check/retry controls."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.outputs: dict[str, str] = {}
        self.source_id = 0
        self.checker: (
            Generator[dict[str, str | int], None, dict[str, bool | list[str]]] | None
        ) = None
        self.button = Gtk.Button(label=_("Check companion files"))
        self.button.connect("clicked", self.cb_clicked)
        self.pack_start(self.button, False, False, 0)
        self.progress = Gtk.ProgressBar()
        self.progress.set_no_show_all(True)
        self.pack_start(self.progress, False, False, 0)
        self.status = text_label(_("Companion files have not been checked."))
        self.pack_start(self.status, False, False, 0)
        self.connect("destroy", self.cb_destroy)
        self.show_all()
        self.set_no_show_all(True)
        self.hide()

    def configure(self, outputs: dict[str, str], success: bool) -> None:
        """Enable the check only for a successful built-in GEDCOM export."""
        self.cb_stop()
        self.outputs = dict(outputs)
        self.set_visible(
            bool(success and outputs.get("gedcom") and outputs.get("companion"))
        )
        self.button.set_sensitive(self.get_visible())
        self.button.set_label(_("Check companion files"))
        self.progress.hide()
        self.status.set_text(_("Companion files have not been checked."))

    def cb_clicked(self, _button: Gtk.Button) -> None:
        """Start a new integrity check or cancel the active check."""
        if self.source_id:
            self.cb_stop()
            self.button.set_label(_("Check companion files"))
            self.status.set_text(
                _("Check cancelled. No complete integrity result is available.")
            )
            self.button.set_sensitive(True)
            return
        from gramps.plugins.export.exportgedcom import verify_companion_files

        self.checker = verify_companion_files(
            self.outputs["gedcom"], self.outputs["companion"]
        )
        self.button.set_label(_("Stop check"))
        self.button.set_sensitive(True)
        self.progress.set_fraction(0)
        self.progress.show()
        self.status.set_text(_("Checking GEDCOM and companion files…"))
        self.source_id = GLib.idle_add(self.cb_check_batch)

    def cb_stop(self) -> None:
        """Cancel scheduled reads and close the verifier generator."""
        if self.source_id:
            GLib.source_remove(self.source_id)
            self.source_id = 0
        if self.checker is not None:
            self.checker.close()
            self.checker = None

    def cb_destroy(self, _widget: Gtk.Widget) -> None:
        """Release scheduled work when the result page is closed."""
        self.cb_stop()

    def cb_check_batch(self) -> bool:
        """Advance bounded reads while keeping the result page responsive."""
        assert self.checker is not None
        try:
            for _index in range(8):
                update = next(self.checker)
                self.status.set_text(
                    _("Checking: %(path)s") % {"path": update.get("path", "")}
                )
                self.progress.pulse()
        except StopIteration as finished:
            result = finished.value
            self.checker = None
            self.source_id = 0
            self.button.set_label(_("Check companion files"))
            self.button.set_sensitive(True)
            self.progress.hide()
            details = "\n".join(result["checked"] + result["errors"])
            if result["complete"]:
                self.status.set_text(
                    _(
                        "File integrity checked. The recovery package was read, but a restore was not tested."
                    )
                    + "\n"
                    + details
                )
            else:
                self.button.set_label(_("Retry companion check"))
                self.status.set_text(
                    _("Companion integrity check failed:") + "\n" + details
                )
            return False
        except Exception as error:
            self.cb_stop()
            self.button.set_label(_("Retry companion check"))
            self.button.set_sensitive(True)
            self.progress.hide()
            self.status.set_text(
                _("Check stopped before completion: %(error)s")
                % {"error": str(error) or type(error).__name__}
            )
            return False
        return True


def result_information(
    filename: str,
    success: bool,
    module: str,
    diagnostic: str = "",
    *,
    exchange: bool = False,
) -> str:
    """Report observable output and recovery limits without reopening a tree."""
    if not success:
        information = _(
            "The exporter did not report success. A partial output may exist; do not rely on it for recovery."
        )
        if not diagnostic:
            return information + "\n\n" + _("No further error details were provided.")
        return (
            information
            + "\n\n"
            + _("Error details from this export attempt:")
            + "\n"
            + diagnostic
        )
    if filename:
        try:
            with open(filename, "rb") as stream:
                stream.read(1)
                size = os.fstat(stream.fileno()).st_size
            output = _("Output is readable: %(size)d bytes\n%(path)s") % {
                "size": size,
                "path": filename,
            }
        except (OSError, ValueError):
            output = _(
                "The exporter reported success, but the output file could not be verified as readable."
            )
    else:
        output = _(
            "The exporter reported success. It manages its own output destination."
        )
    information = (
        output
        + "\n\n"
        + format_guidance(module, exchange)[1]
        + "\n\n"
        + _(
            "Restore into a separate family tree to check recovery. Keep your current tree and original media until that check succeeds."
        )
    )
    if diagnostic:
        information += (
            "\n\n" + _("Error details from this export attempt:") + "\n" + diagnostic
        )
    return information
