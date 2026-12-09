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

"""Exercise the cached source inspector with fictional offline provenance."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from types import SimpleNamespace as Item
from typing import Any
from unittest import TestCase, skipUnless
from unittest.mock import patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.fs.fs_import import deserializer, normalize_source_url
from gramps.gen.fs.utils.events import source_attachments
from gramps.gui.fs.sourceinspector import (
    SourceInspector,
    attached_people,
    cached_media_sources,
    media_attachments,
    media_reference_card,
    source_text,
    source_timestamp,
    source_url,
)


def labels(widget: Gtk.Widget) -> list[str]:
    """Collect displayed text without opening links or changing records."""
    result = [widget.get_text()] if isinstance(widget, Gtk.Label) else []
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            result.extend(labels(child))
    return result


# -------------------------------------------------------------------------
# SourceInspectorTest
# -------------------------------------------------------------------------
class SourceInspectorTest(TestCase):
    """Keep cached provenance factual, navigable and isolated from fetching."""

    def setUp(self) -> None:
        """Create two sources with distinct attachment ownership."""
        self.reference = Item(
            descriptionId="S1",
            attribution=Item(
                contributor=Item(resourceId="CONTRIBUTOR-1"), modified=1704067200000
            ),
        )
        self.person = Item(
            id="P1",
            sources=[self.reference],
            names=[],
            facts=[Item(id="F1", type="Birth", sources=[self.reference])],
            _spouses=[
                Item(
                    id="R1",
                    person1=Item(resourceId="P1"),
                    person2=Item(resourceId="P2"),
                    sources=[self.reference],
                    facts=[],
                    names=[],
                )
            ],
        )
        self.sources = {
            "S1": Item(
                titles=[Item(value="<b>Original title</b>")],
                citations=[Item(value="Fictional register, page 12")],
                descriptions=[Item(value="Cached description")],
                about="https://example.invalid/source",
                resourceType="DEFAULT",
                created=0,
                mediaType="",
            ),
            "S2": Item(
                titles=[Item(value="Second source")],
                mediaType="image/jpeg",
                about="https://example.invalid/image",
            ),
        }
        self.cache = patch.dict(
            deserializer.SourceDescription._index, self.sources, clear=True
        )
        self.cache.start()
        self.addCleanup(self.cache.stop)
        people = patch.dict(
            deserializer.Person.index,
            {
                "P1": Item(display=Item(name="Fictional person")),
                "P2": Item(display=None, names=[]),
            },
            clear=True,
        )
        people.start()
        self.addCleanup(people.stop)

    def test_related_people_are_unique_explicit_attachment_owners(self) -> None:
        """Repeated fact/profile links and relationship participants deduplicate."""
        self.assertEqual(attached_people(self.person, "S1"), ["P1", "P2"])
        self.assertEqual(attached_people(self.person, "unknown"), [])
        self.person._spouses[0].person2 = None
        self.assertEqual(attached_people(self.person, "S1"), ["P1"])

    @skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_details_are_plain_cached_values_without_retrieval_claims(self) -> None:
        """Inspecting provenance neither mutates cache nor invents metadata."""
        before = deepcopy(self.sources)
        panel = SourceInspector(self.person)
        self.addCleanup(panel.destroy)
        text = labels(panel.details)
        self.assertIn("<b>Original title</b>", text)
        self.assertIn("Cached description", text)
        self.assertNotIn("Retrieved date", text)
        self.assertNotIn("1970-01-01 00:00 UTC", text)
        self.assertIn("Attachment contributor ID", text)
        self.assertIn("CONTRIBUTOR-1", text)
        self.assertEqual(panel.people_label.get_text(), "Related people (2)")
        self.assertIn("Name not retrieved", labels(panel.people))
        self.assertEqual(self.sources, before)

    @skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_source_switch_updates_both_pages_and_ignores_unknown_ids(self) -> None:
        """Selecting another source does not retain unrelated people or metadata."""
        self.person.sources.append(Item(descriptionId="S2", attribution=None))
        panel = SourceInspector(self.person)
        self.addCleanup(panel.destroy)
        self.assertTrue(panel.selector.get_visible())
        panel.select_source("S2")
        self.assertIn("Second source", labels(panel.details))
        self.assertNotIn("Cached description", labels(panel.details))
        self.assertEqual(panel.people_label.get_text(), "Related people (1)")
        panel.select_source("local-only-citation")
        self.assertEqual(panel.selector.get_active_id(), "S2")
        self.assertEqual(cached_media_sources(self.person), ["S2"])

    @skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_empty_or_unretrieved_sources_keep_original_identifiers(self) -> None:
        """Missing cache entries and profiles have explicit empty states."""
        with patch.dict(deserializer.SourceDescription._index, {}, clear=True):
            panel = SourceInspector(self.person)
            self.addCleanup(panel.destroy)
            self.assertIn("Source details not retrieved", labels(panel.details))
            self.assertIn("S1", labels(panel.details))
        empty = SourceInspector(None)
        self.addCleanup(empty.destroy)
        self.assertFalse(empty.source_ids)
        self.assertFalse(empty.selector.get_visible())

    def test_source_links_preserve_external_origins_and_reject_unsafe_urls(
        self,
    ) -> None:
        """Lookalike domains cannot acquire FamilySearch identity."""
        for url in (
            "https://notfamilysearch.org/path?q=1#page",
            "https://familysearch.org.example.invalid/path",
            "https://example.invalid/original",
        ):
            self.assertEqual(source_url(Item(about=url)), url)
        self.assertEqual(
            normalize_source_url("https://api.familysearch.org/path/?q=1#page"),
            "https://www.familysearch.org/path?q=1#page",
        )
        for url in (
            "file:///private",
            "javascript:alert(1)",
            "https://[bad",
            "https:///empty",
            "https://user:pass@familysearch.org/path",
            "http://example.invalid/path",
            "/relative",
        ):
            self.assertEqual(source_url(Item(about=url)), "", url)

    def test_source_text_and_timestamps_do_not_invent_retrieval_dates(self) -> None:
        """Unspecified/invalid timestamps stay absent; source text is stable."""
        self.assertEqual(
            source_text([Item(value="B"), Item(value="A"), Item(value="A")]), "A\n\nB"
        )
        for value in (None, 0, "unknown", True, 10**99, float("inf")):
            self.assertEqual(source_timestamp(value), "")
        self.assertEqual(source_timestamp(1704067200000), "2024-01-01 00:00 UTC")

    def test_profile_and_relationship_media_keep_unresolved_references(self) -> None:
        """Missing descriptions stay visible without becoming selected citations."""
        self.person.media = [
            Item(id="M1", descriptionId="missing", description="#missing")
        ]
        relationship = self.person._spouses[0]
        relationship.media = [Item(id="M2", descriptionId="S2")]
        self.person._parents = [relationship]
        before = list(source_attachments(self.person))
        result = media_attachments(self.person)
        self.assertEqual(
            [(item.owner_kind, item.owner_id, item.reference.id) for item in result],
            [("Person", "P1", "M1"), ("Relationship", "R1", "M2")],
        )
        self.assertEqual(list(source_attachments(self.person)), before)
        self.assertEqual(media_attachments(None), [])

    def test_media_classified_sources_retain_name_fact_and_parent_ownership(
        self,
    ) -> None:
        """Sharing an image ID cannot flatten independently owned evidence."""
        reference = Item(descriptionId="S2")
        self.person.names = [Item(id="N1", type="BirthName", sources=[reference])]
        self.person.facts[0].sources = [reference]
        self.person._parentsCP = [
            Item(
                id="CP1",
                parent1=Item(resourceId="PARENT"),
                parent1Facts=[
                    Item(id="PF1", type="BiologicalParent", sources=[reference])
                ],
            )
        ]
        result = media_attachments(self.person)
        self.assertEqual(len(result), 3)
        self.assertEqual({item.conclusion_id for item in result}, {"N1", "F1", "PF1"})
        parent = next(item for item in result if item.conclusion_id == "PF1")
        self.assertEqual(parent.parent_id, "PARENT")
        self.assertEqual(parent.owner_id, "CP1")
        self.assertTrue(all(item.reference_kind == "sources" for item in result))

    def test_legacy_parent_child_media_sources_keep_relationship_context(self) -> None:
        """Legacy ParentChild media is displayed without changing citation ingress."""
        self.person._parents = [
            Item(id="PC1", sources=[Item(descriptionId="S2")], facts=[])
        ]
        result = media_attachments(self.person)
        self.assertEqual(len(result), 1)
        self.assertEqual(
            (result[0].owner_kind, result[0].owner_id), ("Relationship", "PC1")
        )
        self.assertNotIn(
            "PC1", [item.owner_id for item in source_attachments(self.person)]
        )

    def test_nested_source_media_is_source_owned_and_cycles_are_bounded(self) -> None:
        """A source's attachment is not promoted to the person citing that source."""
        self.sources["S1"].sources = [Item(descriptionId="S2")]
        self.sources["S2"].sources = [Item(descriptionId="S1")]
        result = media_attachments(self.person)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].owner_kind, result[0].owner_id), ("Source", "S1"))
        self.assertEqual(result[0].reference.descriptionId, "S2")

    def test_repeated_relationship_cache_alias_does_not_duplicate_media(self) -> None:
        """One relationship in two cache collections retains one source attachment."""
        relationship = self.person._spouses[0]
        relationship.sources = [Item(id="MEDIA-REF", descriptionId="S2")]
        self.person._parents = [relationship]
        result = media_attachments(self.person)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].owner_id, "R1")

    def test_artifact_type_survives_provider_deserialisation(self) -> None:
        """The documented artifact type remains available for inspection."""
        metadata = deserializer.artifactMetadata()
        deserializer.deserialize_json(
            metadata, {"artifactType": "http://familysearch.org/v1/Image"}
        )
        self.assertEqual(metadata.artifactType, "http://familysearch.org/v1/Image")

    @skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_media_cards_preserve_literal_metadata_and_never_select_files(self) -> None:
        """Qualifiers, tags and rights remain provenance, never executable markup."""
        self.person.media = [
            Item(
                id="M1",
                descriptionId="S2",
                description="https://example.invalid/metadata",
                qualifiers=[Item(name="region", value="<crop & bounds>")],
                tags=[Item(resource="Tag URI", conclusionId="FACT-1")],
                attribution=Item(
                    creator=Item(resourceId="CREATOR-1"),
                    changeMessage="<b>Literal message</b>",
                ),
                links={
                    "image": Item(
                        href="https://example.invalid/original",
                        title="<Original>",
                        type="image/jpeg",
                    )
                },
            )
        ]
        self.sources["S2"].rights = {"Rights statement"}
        self.sources["S2"].componentOf = Item(descriptionId="COLLECTION-1")
        self.sources["S2"].artifactMetadata = [
            Item(
                artifactType="http://familysearch.org/v1/Image",
                filename="original.jpg",
                width=1200,
                height=800,
                size=12345,
                screeningState="provider-state",
                editable=False,
            )
        ]
        before = deepcopy(vars(self.person))
        card = media_reference_card(media_attachments(self.person)[0])
        self.addCleanup(card.destroy)
        text = "\n".join(labels(card))
        for value in (
            "M1",
            "region: <crop & bounds>",
            "FACT-1",
            "CREATOR-1",
            "<b>Literal message</b>",
            "Rights statement",
            "COLLECTION-1",
            "original.jpg",
            "http://familysearch.org/v1/Image",
            "1200",
            "12345",
            "provider-state",
            "False",
            "<Original>",
        ):
            self.assertIn(value, text)
        self.assertEqual(vars(self.person), before)
        self.assertFalse(
            any(isinstance(widget, Gtk.CheckButton) for widget in card.get_children())
        )

    @skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_unresolved_media_and_repeated_references_remain_distinct(self) -> None:
        """Missing descriptions and shared IDs never hide distinct reference details."""
        self.person.media = [
            Item(id="M1", descriptionId="missing", description="#missing"),
            Item(
                id="M2",
                descriptionId="missing",
                description="https://example.invalid/other",
            ),
        ]
        result = media_attachments(self.person)
        self.assertEqual(len(result), 2)
        for item in result:
            card = media_reference_card(item)
            self.addCleanup(card.destroy)
            text = "\n".join(labels(card))
            self.assertIn("Media description not retrieved", text)
            self.assertIn(item.reference.id, text)
            self.assertIn(item.reference.description, text)
