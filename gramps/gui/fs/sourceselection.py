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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Stage cached source choices alongside facts without opening another import."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Literal, cast

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler import get_date
from gramps.gen.db import DbReadBase
from gramps.gen.errors import HandleError, ValidationError
from gramps.gen.fs.fs_import import deserializer
from gramps.gen.fs.fs_import.media import ReviewedFile
from gramps.gen.fs.fs_import.review import review_value
from gramps.gen.fs.person.mixins.helpers import source_reference_metadata
from gramps.gen.fs.utils.events import source_attachments
from gramps.gen.lib import Family, Person
from gramps.gen.types import AnyHandle, EventHandle
from gramps.gen.utils.research import CitationTarget
from gramps.gui.fs.sourceinspector import source_text, source_url, value_label

_ = glocale.translation.gettext


def has_source_content(source: Any) -> bool:
    """Reject an ID-only cache placeholder while retaining metadata-only sources."""
    return source is not None and any(
        getattr(source, key, None)
        for key in (
            "titles",
            "citations",
            "descriptions",
            "about",
            "identifiers",
            "repository",
            "publisher",
            "authors",
            "mediator",
            "componentOf",
            "coverage",
            "artifactMetadata",
            "notes",
        )
    )


# -------------------------------------------------------------------------
# IncomingEventTarget
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class IncomingEventTarget:
    """An explicit attachment to an event selected in this same comparison."""

    kind: Literal["Person", "Family"]
    handle: AnyHandle
    identifier: str
    relationship: str = ""
    participation: bool = False

    @property
    def key(self) -> tuple[str, AnyHandle, str, str]:
        """Keep identical fact IDs in different families independently scoped."""
        return self.kind, self.handle, self.identifier, self.relationship


# -------------------------------------------------------------------------
# SourceChoice
# -------------------------------------------------------------------------
@dataclass
class SourceChoice:
    """Hold one source snapshot and only its explicitly chosen attachments."""

    identifier: str
    title: str
    snapshot: Any
    selected: bool = False
    targets: list[CitationTarget | IncomingEventTarget] = field(default_factory=list)
    modified: str = ""
    contributor: str = ""
    kind: str = "Mention"
    files: list[ReviewedFile] = field(default_factory=list)
    initial_targets: tuple[CitationTarget | IncomingEventTarget, ...] = ()
    initial_kind: str = "Mention"


# -------------------------------------------------------------------------
# LocalFiles
# -------------------------------------------------------------------------
class LocalFiles(Gtk.Box):
    """Choose source attachments inside the existing acceptance review."""

    def __init__(self, files: list[ReviewedFile], changed: Callable[[], None]) -> None:
        """Retain staged choices across field expansion and page changes."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.files, self.changed = files, changed
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.pack_start(self.rows, False, False, 0)
        choose = Gtk.Button(label=_("Add local files…"))
        choose.set_halign(Gtk.Align.START)
        choose.connect("clicked", self.cb_choose)
        self.pack_start(choose, False, False, 0)
        self.status = value_label("")
        self.pack_start(self.status, False, False, 0)
        self.render()

    def render(self) -> None:
        """Display every staged file with its own removal control."""
        for child in self.rows.get_children():
            child.destroy()
        for item in self.files:
            row = Gtk.Box(spacing=6)
            caption = value_label(
                _("%(name)s · %(size)s bytes")
                % {"name": item.path.name, "size": f"{item.identity[2]:,}"}
            )
            caption.set_tooltip_text(str(item.path))
            caption.set_hexpand(True)
            row.pack_start(caption, True, True, 0)
            remove = Gtk.Button.new_from_icon_name(
                "list-remove-symbolic", Gtk.IconSize.BUTTON
            )
            remove.set_tooltip_text(_("Remove attachment: %s") % item.path.name)
            remove.get_accessible().set_name(
                _("Remove attachment: %s") % item.path.name
            )
            remove.connect("clicked", self.cb_remove, item)
            row.pack_start(remove, False, False, 0)
            self.rows.pack_start(row, False, False, 0)
        self.status.set_text(
            _(
                "Accept this source to save copies with its citation. "
                "Files are shared wherever that citation is used. "
                "Originals stay unchanged; copies remain available for Undo and Redo."
            )
            if self.files
            else ""
        )
        self.rows.show_all()

    def cb_choose(self, button: Gtk.Button) -> None:
        """Fingerprint explicit local selections without database writes."""
        parent = self.get_toplevel()
        chooser = Gtk.FileChooserDialog(
            title=_("Choose source attachments"),
            transient_for=parent if isinstance(parent, Gtk.Window) else None,
            action=Gtk.FileChooserAction.OPEN,
        )
        chooser.add_buttons(
            _("Cancel"), Gtk.ResponseType.CANCEL, _("Add files"), Gtk.ResponseType.OK
        )
        chooser.set_select_multiple(True)
        chooser.set_local_only(True)
        try:
            filenames = (
                chooser.get_filenames() if chooser.run() == Gtk.ResponseType.OK else []
            )
        finally:
            chooser.destroy()
        try:
            captured = [ReviewedFile.capture(filename) for filename in filenames]
        except ValidationError as error:
            self.status.set_text(str(error))
            return
        for item in captured:
            if item.digest not in {existing.digest for existing in self.files}:
                self.files.append(item)
        self.render()
        self.changed()

    def cb_remove(self, button: Gtk.Button, item: ReviewedFile) -> None:
        """Remove a staged choice while leaving the original file untouched."""
        self.files.remove(item)
        self.render()
        self.changed()


# -------------------------------------------------------------------------
# SourceSelection
# -------------------------------------------------------------------------
class SourceSelection(Gtk.Box):
    """Embed source and attachment checkboxes in the existing comparison."""

    def __init__(
        self,
        database: DbReadBase,
        person: Person,
        incoming: Any,
        on_change: Callable[[], None],
        on_inspect: Callable[[str], None],
        incoming_events: list[tuple[IncomingEventTarget, str]] | None = None,
    ) -> None:
        """Read cached descriptions and local targets without fetching or writing."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.get_style_context().add_class("gramps-review-board")
        self.database = database
        self.records: dict[tuple[str, AnyHandle], Any] = {}
        self.choices: list[SourceChoice] = []
        self.buttons: list[Gtk.CheckButton] = []
        targets: list[tuple[CitationTarget | IncomingEventTarget, str]] = [
            (CitationTarget("Person", person.handle), _("This person"))
        ]
        self.incoming_buttons: list[tuple[Gtk.CheckButton, IncomingEventTarget]] = []
        owners: list[tuple[str, Person | Family]] = [("Person", person)]
        for handle in person.get_family_handle_list():
            family = database.get_family_from_handle(handle)
            if family:
                owners.append(("Family", family))
                targets.append(
                    (
                        CitationTarget("Family", handle),
                        _("Family %s") % family.gramps_id,
                    )
                )
        seen_events = set()
        for kind, owner in owners:
            self.records[kind, owner.handle] = deepcopy(owner.serialize())
            for index, reference in enumerate(owner.get_event_ref_list()):
                try:
                    event = database.get_event_from_handle(
                        reference.require_reference_handle()
                    )
                except HandleError:
                    event = None
                if event is None:
                    continue
                self.records["Event", event.handle] = deepcopy(event.serialize())
                label = " · ".join(
                    filter(
                        None, (str(event.get_type()), get_date(event), event.gramps_id)
                    )
                )
                if event.handle not in seen_events:
                    seen_events.add(event.handle)
                    targets.append(
                        (
                            CitationTarget("Event", event.handle),
                            _("Whole event: %s") % label,
                        )
                    )
                targets.append(
                    (
                        CitationTarget(
                            cast(Any, kind), owner.handle, index, event.handle
                        ),
                        _("%(owner)s participation %(number)d · %(event)s · %(role)s")
                        % {
                            "owner": owner.gramps_id,
                            "number": index + 1,
                            "event": label,
                            "role": str(reference.get_role()),
                        },
                    )
                )
        targets[1:1] = incoming_events or []
        self.pack_start(
            value_label(
                _(
                    "Tick the sources to save with your selected facts. "
                    "Choose their attachments below. Shared citations are reused; "
                    "existing local source content is retained."
                )
            ),
            False,
            False,
            0,
        )
        identifiers = sorted(
            {
                attachment.reference.descriptionId
                for attachment in source_attachments(incoming)
                if attachment.reference.descriptionId
            }
        )
        metadata = source_reference_metadata(incoming)
        for identifier in identifiers:
            source = deserializer.SourceDescription._index.get(identifier)
            available = has_source_content(source)
            details = metadata.get(identifier, {})
            title = source_text(getattr(source, "titles", [])) or identifier
            initial_kind = details.get("kind", "Mention")
            initial_targets = (targets[0][0],)
            choice = SourceChoice(
                identifier,
                title,
                (review_value(source) if available else None),
                targets=list(initial_targets),
                modified=details.get("modified", ""),
                contributor=details.get("contributor", ""),
                kind=initial_kind,
                initial_targets=initial_targets,
                initial_kind=initial_kind,
            )
            self.choices.append(choice)
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("gramps-person-card")
            button = Gtk.CheckButton()
            button.set_name("source-choice-" + identifier)
            caption = value_label(title)
            caption.set_selectable(False)
            button.add(caption)
            button.set_sensitive(available)
            button.connect("toggled", self.cb_source, choice, on_change)
            self.buttons.append(button)
            card.pack_start(button, False, False, 0)
            if not available:
                card.pack_start(
                    value_label(
                        _("Source details are unavailable. Refresh before importing.")
                    ),
                    False,
                    False,
                    0,
                )
            elif source_url(source):
                card.pack_start(value_label(source_url(source)), False, False, 0)
            for label, value in (
                (_("Attachment modified"), choice.modified),
                (_("Contributor ID"), choice.contributor),
            ):
                if value:
                    card.pack_start(
                        value_label("%s: %s" % (label, value)), False, False, 0
                    )
            classification = Gtk.ComboBoxText()
            for key, label in (
                ("Direct", _("Direct")),
                ("Indirect", _("Indirect")),
                ("Mention", _("Mention")),
            ):
                classification.append(key, label)
            classification.set_active_id(choice.kind)
            classification.set_sensitive(available)
            classification.set_tooltip_text(_("Evidence classification"))
            classification.get_accessible().set_name(_("Evidence classification"))
            classification.connect("changed", self.cb_classification, choice, on_change)
            card.pack_start(classification, False, False, 0)
            inspect = Gtk.Button(label=_("Inspect source"))
            inspect.connect("clicked", self.cb_inspect, identifier, on_inspect)
            inspect.set_halign(Gtk.Align.START)
            card.pack_start(inspect, False, False, 0)
            expander = Gtk.Expander(
                label=_("Attach to: this person · change attachments")
            )
            options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for target, label in targets:
                attach = Gtk.CheckButton()
                caption = value_label(label)
                caption.set_selectable(False)
                attach.add(caption)
                attach.set_active(target in choice.targets)
                if isinstance(target, IncomingEventTarget):
                    attach.set_name("incoming-event-attachment")
                    attach.set_sensitive(False)
                    attach.set_tooltip_text(
                        _("Select a field for this incoming event in Facts first.")
                    )
                    self.incoming_buttons.append((attach, target))
                attach.connect(
                    "toggled", self.cb_attachment, choice, target, expander, on_change
                )
                options.pack_start(attach, False, False, 0)
            expander.add(options)
            card.pack_start(expander, False, False, 0)
            files = LocalFiles(choice.files, on_change)
            files.set_sensitive(available)
            card.pack_start(files, False, False, 0)
            self.pack_start(card, False, False, 0)
        if not identifiers:
            self.pack_start(
                value_label(_("No incoming sources are available in this comparison.")),
                False,
                False,
                0,
            )

    @staticmethod
    def cb_classification(
        combo: Gtk.ComboBoxText, choice: SourceChoice, changed: Callable[[], None]
    ) -> None:
        """Stage the classification displayed beside the selected evidence."""
        choice.kind = combo.get_active_id() or choice.kind
        changed()

    @staticmethod
    def cb_source(
        button: Gtk.CheckButton, choice: SourceChoice, changed: Callable[[], None]
    ) -> None:
        """Stage a source without changing any local record."""
        choice.selected = button.get_active() and choice.snapshot is not None
        changed()

    @staticmethod
    def cb_inspect(
        button: Gtk.Button, identifier: str, inspect: Callable[[str], None]
    ) -> None:
        """Show the existing source inspector without opening an import dialog."""
        inspect(identifier)

    @staticmethod
    def cb_attachment(
        button: Gtk.CheckButton,
        choice: SourceChoice,
        target: CitationTarget | IncomingEventTarget,
        expander: Gtk.Expander,
        changed: Callable[[], None],
    ) -> None:
        """Preserve explicit attachment ownership independently of source selection."""
        if button.get_active() and target not in choice.targets:
            choice.targets.append(target)
        elif not button.get_active() and target in choice.targets:
            choice.targets.remove(target)
        expander.set_label(_("Attachments selected: %d") % len(choice.targets))
        changed()

    def select_all(self, selected: bool) -> None:
        """Expand a bulk choice into the same visible source checkboxes."""
        for button in self.buttons:
            if button.get_sensitive():
                button.set_active(selected)

    def selected(self) -> list[SourceChoice]:
        """Return the sources explicitly selected for this Apply action."""
        return [choice for choice in self.choices if choice.selected]

    def has_staged_choices(self) -> bool:
        """Detect only source, target, classification or file review edits."""
        return any(
            choice.selected
            or tuple(choice.targets) != choice.initial_targets
            or choice.kind != choice.initial_kind
            or bool(choice.files)
            for choice in self.choices
        )

    def sync_events(self, selected: set[tuple[str, AnyHandle, str, str]]) -> None:
        """Enable event destinations only while their incoming facts are selected."""
        for button, target in self.incoming_buttons:
            available = target.key in selected
            button.set_sensitive(available)
            if not available and button.get_active():
                button.set_active(False)

    def validate(self) -> None:
        """Reject changed source content or missing destinations before mutation."""
        for (kind, handle), snapshot in self.records.items():
            record = self.database.method("get_%s_from_handle", kind)(handle)
            if record is None or record.serialize() != snapshot:
                raise ValidationError(
                    _("A source attachment changed. Refresh the comparison.")
                )
        for choice in self.selected():
            source = deserializer.SourceDescription._index.get(choice.identifier)
            if (
                not has_source_content(source)
                or review_value(source) != choice.snapshot
            ):
                raise ValidationError(
                    _("An incoming source changed. Refresh the comparison.")
                )
            if not choice.targets:
                raise ValidationError(
                    _("Choose an attachment for every selected source.")
                )

    def items(self) -> list[tuple[Any, ...]]:
        """Create native source-import items without downloading or modifying files."""
        return [
            (
                choice.identifier,
                choice.modified,
                choice.contributor,
                choice.kind,
                choice.files,
                False,
            )
            for choice in self.selected()
        ]

    def selected_files(self) -> list[ReviewedFile]:
        """Return files only for sources explicitly included in this Apply."""
        return [item for choice in self.selected() for item in choice.files]

    def attachments(
        self,
        events: dict[tuple[str, AnyHandle, str, str], EventHandle] | None = None,
    ) -> dict[str, list[CitationTarget]]:
        """Resolve pending destinations only from events applied in this transaction."""
        result: dict[str, list[CitationTarget]] = {}
        for choice in self.selected():
            resolved = []
            for target in choice.targets:
                if isinstance(target, CitationTarget):
                    resolved.append(target)
                    continue
                handle = (events or {}).get(target.key)
                if not handle:
                    raise ValidationError(
                        _("Select a fact for every incoming event attachment.")
                    )
                owner = self.database.method("get_%s_from_handle", target.kind)(
                    target.handle
                )
                indexes = (
                    [
                        index
                        for index, reference in enumerate(owner.get_event_ref_list())
                        if reference.ref == handle
                    ]
                    if owner
                    else []
                )
                if not indexes or (target.participation and len(indexes) != 1):
                    raise ValidationError(
                        _("The incoming event attachment is missing or ambiguous.")
                    )
                resolved.append(
                    CitationTarget(target.kind, target.handle, indexes[0], handle)
                    if target.participation
                    else CitationTarget("Event", handle)
                )
            result[choice.identifier] = list(dict.fromkeys(resolved))
        return result
