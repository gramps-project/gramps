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

"""Read cached incoming source provenance without retrieving or importing data."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.fs.fs_import import deserializer, normalize_source_url
from gramps.gen.fs.utils.events import SourceAttachment, source_attachments

_ = glocale.translation.gettext


def source_text(items: Any) -> str:
    """Join distinct cached text values in stable order."""
    return "\n\n".join(
        sorted({str(item.value) for item in items or [] if getattr(item, "value", "")})
    )


def source_url(source: Any) -> str:
    """Offer only credential-free HTTPS originals for explicit browser opening."""
    try:
        original = getattr(source, "about", "") or ""
        origin = urlsplit(original)
        if not origin.hostname or origin.username or origin.password:
            return ""
        url = normalize_source_url(original)
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname
            and not (parts.username or parts.password)
        ):
            return url
    except ValueError:
        pass
    return ""


def source_timestamp(value: Any) -> str:
    """Format a GEDCOM X millisecond timestamp, never as a retrieval date."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return ""
    try:
        return datetime.fromtimestamp(value / 1000, timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    except (OverflowError, OSError, ValueError):
        return ""


def attached_people(person: Any, source_id: str) -> list[str]:
    """Resolve explicit attachment owners, without claiming historical subjects."""
    identifiers: set[str] = set()
    relationships = {
        getattr(item, "id", ""): item for item in getattr(person, "_spouses", []) or []
    }
    for collection in ("_parentsCP", "_childrenCP"):
        relationships.update(
            {
                getattr(item, "id", ""): item
                for item in getattr(person, collection, []) or []
            }
        )
    for attachment in source_attachments(person):
        if attachment.reference.descriptionId != source_id:
            continue
        if attachment.owner_kind == "Person":
            identifiers.add(attachment.owner_id)
        else:
            relationship = relationships.get(attachment.owner_id)
            if attachment.parent_id:
                identifiers.add(attachment.parent_id)
                identifiers.add(
                    getattr(getattr(relationship, "child", None), "resourceId", "")
                    or ""
                )
                continue
            for role in ("person1", "person2", "parent1", "parent2", "child"):
                identifiers.add(
                    getattr(getattr(relationship, role, None), "resourceId", "") or ""
                )
    return sorted(identifiers - {""})


def cached_media_sources(person: Any) -> list[str]:
    """Return attached sources explicitly described as media in the cache."""
    identifiers = {item.reference.descriptionId for item in source_attachments(person)}
    return sorted(
        identifier
        for identifier in identifiers
        if is_media_description(deserializer.SourceDescription._index.get(identifier))
    )


# -------------------------------------------------------------------------
# MediaAttachment
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class MediaAttachment(SourceAttachment):
    """A display-only media reference; never an implicit citation selection."""

    reference_kind: str = "media"


def media_attachments(person: Any) -> list[MediaAttachment]:
    """Keep cached media ownership, unresolved references and source provenance."""
    if person is None:
        return []
    entries = []
    sources = list(source_attachments(person))
    pending = [item.reference.descriptionId for item in sources]
    for item in sources:
        source = deserializer.SourceDescription._index.get(item.reference.descriptionId)
        if is_media_description(source):
            entries.append(MediaAttachment(**vars(item), reference_kind="sources"))
    owners = [("Person", person)]
    seen_owners = {id(person)}
    for collection in (
        "_spouses",
        "_parentsCP",
        "_childrenCP",
        "_parents",
        "_children",
    ):
        for owner in getattr(person, collection, []) or []:
            if id(owner) in seen_owners:
                continue
            seen_owners.add(id(owner))
            kind = (
                "ChildAndParentsRelationship"
                if collection.endswith("CP")
                else "Relationship"
            )
            owners.append((kind, owner))
    for kind, owner in owners:
        for reference in getattr(owner, "media", []) or []:
            entries.append(
                MediaAttachment(kind, getattr(owner, "id", "") or "", "", "", reference)
            )
            pending.append(getattr(reference, "descriptionId", "") or "")
        # Legacy ParentChild links are not part of source_attachments; retain
        # their media-classified sources here without widening citation import.
        if (
            kind == "Relationship"
            and not any(owner is link for link in getattr(person, "_spouses", []) or [])
            and any(
                owner is link
                for collection in ("_parents", "_children")
                for link in getattr(person, collection, []) or []
            )
        ):
            for conclusion in [owner, *list(getattr(owner, "facts", []) or [])]:
                for reference in getattr(conclusion, "sources", []) or []:
                    identifier = getattr(reference, "descriptionId", "") or ""
                    pending.append(identifier)
                    if is_media_description(
                        deserializer.SourceDescription._index.get(identifier)
                    ):
                        entries.append(
                            MediaAttachment(
                                kind,
                                getattr(owner, "id", "") or "",
                                (
                                    getattr(conclusion, "id", "")
                                    if conclusion is not owner
                                    else ""
                                ),
                                (
                                    getattr(conclusion, "type", "")
                                    if conclusion is not owner
                                    else ""
                                ),
                                reference,
                                reference_kind="sources",
                            )
                        )
    seen_sources = set()
    while pending:
        identifier = pending.pop()
        if not identifier or identifier in seen_sources:
            continue
        seen_sources.add(identifier)
        source = deserializer.SourceDescription._index.get(identifier)
        for reference in getattr(source, "sources", []) or []:
            nested_id = getattr(reference, "descriptionId", "") or ""
            pending.append(nested_id)
            if is_media_description(
                deserializer.SourceDescription._index.get(nested_id)
            ):
                entries.append(
                    MediaAttachment(
                        "Source",
                        identifier,
                        "",
                        "",
                        reference,
                        reference_kind="sources",
                    )
                )
    return sorted(
        entries,
        key=lambda item: (
            item.owner_kind,
            item.owner_id,
            item.parent_id,
            item.conclusion_type,
            item.conclusion_id,
            item.reference_kind,
            getattr(item.reference, "descriptionId", "") or "",
            getattr(item.reference, "id", "") or "",
            getattr(item.reference, "description", "") or "",
        ),
    )


def is_media_description(source: Any) -> bool:
    """Recognise provider-declared media without guessing from a URL suffix."""
    return bool(
        source
        and (
            (getattr(source, "mediaType", "") or "").startswith(
                ("image/", "audio/", "video/")
            )
            or (getattr(source, "resourceType", "") or "").rsplit("/", 1)[-1]
            == "DigitalArtifact"
        )
    )


def media_reference_card(item: MediaAttachment) -> Gtk.Widget:
    """Render retrieved provenance literally without downloading or selecting data."""
    reference = item.reference
    identifier = getattr(reference, "descriptionId", "") or ""
    source = deserializer.SourceDescription._index.get(identifier)
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.get_style_context().add_class("gramps-person-card")
    card.pack_start(
        value_label(
            source_text(getattr(source, "titles", []))
            or identifier
            or _("Media reference"),
            "gramps-person-section",
        ),
        False,
        False,
        0,
    )
    owner_label = {
        "Person": _("Person"),
        "Relationship": _("Relationship"),
        "ChildAndParentsRelationship": _("Parents and child"),
        "Source": _("Source"),
    }[item.owner_kind]
    context = " · ".join(
        filter(
            None,
            (
                owner_label,
                item.owner_id,
                item.conclusion_type.rsplit("/", 1)[-1],
                item.conclusion_id,
                (_("Parent: %s") % item.parent_id) if item.parent_id else "",
            ),
        )
    )
    card.pack_start(value_label(context), False, False, 0)
    card.pack_start(
        value_label(
            _("Attached media reference")
            if item.reference_kind == "media"
            else _("Media described by a source reference")
        ),
        False,
        False,
        0,
    )
    if source is None:
        card.pack_start(
            value_label(
                _(
                    "Media description not retrieved. This reference is not a local file."
                )
            ),
            False,
            False,
            0,
        )
    else:
        card.pack_start(
            value_label(
                getattr(source, "mediaType", "")
                or getattr(source, "resourceType", "")
                or ""
            ),
            False,
            False,
            0,
        )
    details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

    def add_field(title: str, value: Any) -> None:
        """Retain literal provider metadata, including false flags and zero values."""
        if value is not None and value != "":
            details.pack_start(
                value_label(
                    _("%(field)s: %(value)s") % {"field": title, "value": value}
                ),
                False,
                False,
                0,
            )

    add_field(_("Reference ID"), getattr(reference, "id", ""))
    add_field(_("Description ID"), identifier)
    add_field(_("Description locator"), getattr(reference, "description", ""))
    attribution = getattr(reference, "attribution", None)
    for title, key in (
        (_("Contributor ID"), "contributor"),
        (_("Creator ID"), "creator"),
    ):
        agent = getattr(attribution, key, None)
        add_field(
            title, getattr(agent, "resourceId", "") or getattr(agent, "resource", "")
        )
    for title, key in (
        (_("Attachment created"), "created"),
        (_("Attachment modified"), "modified"),
    ):
        add_field(title, source_timestamp(getattr(attribution, key, None)))
    add_field(_("Change message"), getattr(attribution, "changeMessage", ""))
    add_field(
        _("Change message locator"), getattr(attribution, "changeMessageResource", "")
    )
    for qualifier in sorted(
        getattr(reference, "qualifiers", []) or [],
        key=lambda value: (
            getattr(value, "name", "") or "",
            getattr(value, "value", "") or "",
        ),
    ):
        add_field(
            _("Reference qualifier"),
            "%s: %s"
            % (
                getattr(qualifier, "name", "") or "",
                getattr(qualifier, "value", "") or "",
            ),
        )
    for tag in getattr(reference, "tags", []) or []:
        add_field(
            _("Reference tag"),
            " · ".join(
                filter(
                    None,
                    (getattr(tag, "resource", ""), getattr(tag, "conclusionId", "")),
                )
            ),
        )
    for title, key in (
        (_("Citation text"), "citations"),
        (_("Description"), "descriptions"),
    ):
        add_field(title, source_text(getattr(source, key, [])))
    for relation, link in sorted((getattr(reference, "links", None) or {}).items()):
        add_field(_("Reference link relation"), relation)
        for title, key in (
            (_("Link locator"), "href"),
            (_("Link title"), "title"),
            (_("Link media type"), "type"),
            (_("Link language"), "hreflang"),
            (_("Link template"), "template"),
            (_("Accepted media types"), "accept"),
            (_("Allowed methods"), "allow"),
            (_("Link count"), "count"),
            (_("Link offset"), "offset"),
            (_("Link results"), "results"),
        ):
            add_field(title, getattr(link, key, None))
    for title, key in (
        (_("Source created"), "created"),
        (_("Source modified"), "modified"),
        (_("Source published"), "published"),
    ):
        add_field(title, source_timestamp(getattr(source, key, None)))
    add_field(_("Rights"), "\n".join(sorted(getattr(source, "rights", []) or [])))
    component = getattr(source, "componentOf", None)
    add_field(
        _("Part of source"),
        getattr(component, "descriptionId", "")
        or getattr(component, "description", ""),
    )
    for metadata in getattr(source, "artifactMetadata", []) or []:
        for title, key in (
            (_("Provider artifact type"), "artifactType"),
            (_("Provider filename"), "filename"),
            (_("Width in pixels"), "width"),
            (_("Height in pixels"), "height"),
            (_("Provider file size in bytes"), "size"),
            (_("Provider screening state"), "screeningState"),
            (_("Provider display state"), "displayState"),
            (_("Provider editable flag"), "editable"),
        ):
            add_field(title, getattr(metadata, key, None))
        for qualifier in getattr(metadata, "qualifiers", []) or []:
            add_field(
                _("File qualifier"),
                "%s: %s"
                % (
                    getattr(qualifier, "name", "") or "",
                    getattr(qualifier, "value", "") or "",
                ),
            )
    expander = Gtk.Expander(label=_("Reference and provenance"))
    expander.add(details)
    card.pack_start(expander, False, False, 0)
    url = source_url(source)
    if url:
        card.pack_start(
            Gtk.LinkButton.new_with_label(url, _("Open original")), False, False, 0
        )
    return card


def value_label(text: str, style: str = "") -> Gtk.Label:
    """Build a wrapping plain-text label for untrusted source content."""
    label = Gtk.Label(label=text, xalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(32)
    label.set_selectable(True)
    if style:
        label.get_style_context().add_class(style)
    return label


# -------------------------------------------------------------------------
# SourceInspector
# -------------------------------------------------------------------------
class SourceInspector(Gtk.Box):
    """Keep one selected source and its related attachment owners together."""

    def __init__(self, person: Any) -> None:
        """Render only records already held by the current comparison cache."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_name("comparison-source-inspector")
        self.get_style_context().add_class("gramps-source-inspector")
        self.person = person
        self.source_ids = list(
            dict.fromkeys(
                item.reference.descriptionId for item in source_attachments(person)
            )
        )
        self.selector = Gtk.ComboBoxText()
        self.selector.set_name("comparison-source-selector")
        self.selector.set_tooltip_text(_("Choose an incoming source to inspect"))
        self.selector.get_accessible().set_name(_("Incoming source"))
        for identifier in self.source_ids:
            source = deserializer.SourceDescription._index.get(identifier)
            self.selector.append(
                identifier, source_text(getattr(source, "titles", [])) or identifier
            )
        for renderer in self.selector.get_cells():
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            renderer.set_property("width-chars", 24)
        self.selector.set_no_show_all(True)
        self.selector.set_visible(len(self.source_ids) > 1)
        self.pack_start(self.selector, False, False, 0)
        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.notebook.get_style_context().add_class("gramps-inspector-tabs")
        self.details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.people = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.people_label = Gtk.Label(label=_("Related people"))
        for host, tab in (
            (self.details, Gtk.Label(label=_("Source details"))),
            (self.people, self.people_label),
        ):
            host.get_style_context().add_class("gramps-review-sources")
            host.set_valign(Gtk.Align.START)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.add(host)
            self.notebook.append_page(scroll, tab)
        self.pack_start(self.notebook, True, True, 0)
        self.selector.connect("changed", self.cb_source_changed)
        if self.source_ids:
            self.selector.set_active(0)
        else:
            self.cb_source_changed(self.selector)

    def select_source(self, identifier: str) -> None:
        """Follow an incoming table selection without changing its multiselection."""
        if identifier in self.source_ids:
            self.selector.set_active_id(identifier)

    def add_field(self, card: Gtk.Box, title: str, text: str) -> None:
        """Show only metadata that is actually present in the cache."""
        if text:
            field = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            field.pack_start(value_label(title, "gramps-caption"), False, False, 0)
            field.pack_start(value_label(text), False, False, 0)
            card.pack_start(field, False, False, 0)

    def cb_source_changed(self, selector: Gtk.ComboBoxText) -> None:
        """Update both inspector pages using the same selected cached source."""
        for host in (self.details, self.people):
            for child in host.get_children():
                child.destroy()
        identifier = selector.get_active_id() or ""
        source = deserializer.SourceDescription._index.get(identifier)
        title = source_text(getattr(source, "titles", []))
        self.details.pack_start(
            value_label(
                title or _("Source details not retrieved"), "gramps-person-section"
            ),
            False,
            False,
            0,
        )
        if identifier:
            self.details.pack_start(
                value_label(_("Source information"), "gramps-caption"), False, False, 0
            )
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            card.get_style_context().add_class("gramps-person-card")
            for label, text in (
                (_("Citation text"), source_text(getattr(source, "citations", []))),
                (_("Description"), source_text(getattr(source, "descriptions", []))),
                (
                    _("Source notes"),
                    "\n\n".join(
                        sorted(
                            note.text
                            for note in getattr(source, "notes", []) or []
                            if note.text
                        )
                    ),
                ),
                (
                    _("Record date"),
                    getattr(getattr(source, "_date", None), "original", "")
                    or str(getattr(getattr(source, "_date", None), "formal", "") or ""),
                ),
                (_("Collection"), str(getattr(source, "_collection", "") or "")),
                (
                    _("Resource type"),
                    str(getattr(source, "resourceType", "") or "").rsplit("/", 1)[-1],
                ),
                (_("Media type"), getattr(source, "mediaType", "") or ""),
                (_("Record ID"), identifier),
            ):
                self.add_field(card, label, text)
            for label, key in (
                (_("Source created"), "created"),
                (_("Source modified"), "modified"),
                (_("Source published"), "published"),
            ):
                self.add_field(
                    card, label, source_timestamp(getattr(source, key, None))
                )
            url = source_url(source)
            if url:
                link = Gtk.LinkButton.new_with_label(url, _("View original source"))
                card.pack_start(link, False, False, 0)
            self.details.pack_start(card, False, False, 0)
            contexts = Gtk.Expander(label=_("Attachment details"))
            context_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            seen: set[tuple[str, ...]] = set()
            for attachment in source_attachments(self.person):
                if attachment.reference.descriptionId != identifier:
                    continue
                attribution = getattr(attachment.reference, "attribution", None)
                contributor = (
                    getattr(getattr(attribution, "contributor", None), "resourceId", "")
                    or ""
                )
                modified = source_timestamp(getattr(attribution, "modified", None))
                attachment_key = (
                    attachment.owner_kind,
                    attachment.owner_id,
                    attachment.conclusion_type,
                    attachment.conclusion_id,
                    attachment.parent_id,
                    contributor,
                    modified,
                )
                if attachment_key in seen:
                    continue
                seen.add(attachment_key)
                context = " · ".join(
                    filter(
                        None,
                        (
                            (
                                _("Person")
                                if attachment.owner_kind == "Person"
                                else _("Relationship")
                            ),
                            attachment.owner_id,
                            attachment.conclusion_type.rsplit("/", 1)[-1],
                            attachment.conclusion_id,
                            (
                                (_("Parent: %s") % attachment.parent_id)
                                if attachment.parent_id
                                else ""
                            ),
                        ),
                    )
                )
                context_box.pack_start(value_label(context), False, False, 0)
                self.add_field(context_box, _("Attachment contributor ID"), contributor)
                self.add_field(context_box, _("Attachment modified"), modified)
            contexts.add(context_box)
            self.details.pack_start(contexts, False, False, 0)
            if url:
                original = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
                original.get_style_context().add_class("gramps-source-original")
                original.pack_start(
                    value_label(_("Images and full details"), "gramps-person-section"),
                    False,
                    False,
                    0,
                )
                original.pack_start(
                    value_label(
                        _(
                            "Open the original source to check for record images and access conditions."
                        )
                    ),
                    False,
                    False,
                    0,
                )
                original.pack_start(
                    Gtk.LinkButton.new_with_label(url, _("Open original")),
                    False,
                    False,
                    0,
                )
                self.details.pack_start(original, False, False, 0)
        else:
            self.details.pack_start(
                value_label(
                    _("No source details are available in the retrieved profile.")
                ),
                False,
                False,
                0,
            )
        identifiers = attached_people(self.person, identifier) if identifier else []
        self.people_label.set_text(_("Related people (%d)") % len(identifiers))
        self.people.pack_start(
            value_label(
                _(
                    "Profiles and relationship participants attached to this source. These attachments do not establish who appears in the historical record."
                )
            ),
            False,
            False,
            0,
        )
        for person_id in identifiers:
            person = deserializer.Person.index.get(person_id)
            name = getattr(getattr(person, "display", None), "name", "") or ""
            if not name:
                preferred = next(
                    (
                        item
                        for item in getattr(person, "names", []) or []
                        if getattr(item, "preferred", False)
                    ),
                    None,
                )
                name = " · ".join(
                    sorted(
                        {
                            form.fullText
                            for form in getattr(preferred, "nameForms", []) or []
                            if getattr(form, "fullText", "")
                        }
                    )
                )
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.get_style_context().add_class("gramps-person-card")
            card.pack_start(
                value_label(name or _("Name not retrieved"), "gramps-person-section"),
                False,
                False,
                0,
            )
            card.pack_start(value_label(person_id), False, False, 0)
            self.people.pack_start(card, False, False, 0)
        if not identifiers:
            self.people.pack_start(
                value_label(_("No related attachment owners are available.")),
                False,
                False,
                0,
            )
        self.details.show_all()
        self.people.show_all()
