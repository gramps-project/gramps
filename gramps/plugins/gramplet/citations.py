# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011 Nick Hall
# Copyright (C) 2011 Tim G L Lyons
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

"""Read every native citation visit with its actual evidence-owning detail."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Generator, Iterator
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.datehandler._dateutils import get_date
from gramps.gen.types import CitationHandle, PrimaryObjectHandle
from gramps.gui.editors import EditCitation, EditSource
from gramps.gui.eventinspector import EventParticipation, edit_participation
from gramps.gui.evidenceinspector import (
    EvidenceAttachmentTarget,
    add_record_evidence,
    confidence_text,
    maintain_evidence_attachment,
)
from gramps.gui.listmodel import ListModel, NOSORT
from gramps.gui.mediaattachments import (
    MediaAttachmentTarget,
    edit_media_attachment,
    media_reference_snapshot,
)
from gramps.gui.persondetails import (
    PersonDetailTarget,
    edit_person_detail,
    person_detail_objects,
)
from gramps.gui.recordattributes import RecordAttributeTarget, edit_record_attribute
from gramps.gui.recorddetails import RecordDetailTarget, maintain_record_detail
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.plugins.gramplet.referencegramplet import ReferenceGramplet

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
# Citations
# -------------------------------------------------------------------------
class Citations(ReferenceGramplet):
    """Keep original Source groups and every repeated evidence traversal visit."""

    record_kind = "Citation"
    edit_label = _("Edit shared Citation")
    observed_kinds = (
        "person",
        "family",
        "event",
        "media",
        "place",
        "citation",
        "source",
    )

    def build_gui(self) -> PersistentTreeView:
        """Keep the original six column positions and persistent preference key."""
        self.set_tooltip(
            _(
                "Double-click on a row to edit the selected Source or Citation. Reference actions open its evidence owner."
            )
        )
        tree = PersistentTreeView(self.uistate, __name__)
        titles = [
            ("", NOSORT, 50),
            (_("Source/Date"), 1, 350),
            (_("Volume/Page"), 2, 150),
            (_("Confidence Level"), 3, 150),
            (_("Author"), 4, 200),
            (_("Publisher"), 5, 150),
        ]
        self.model = ListModel(
            tree, titles, list_mode="tree", right_click=self.cb_right_click
        )
        self.source_nodes: dict[
            tuple[str, PrimaryObjectHandle | None], Gtk.TreeIter
        ] = {}
        return tree

    def staging_model(self) -> Gtk.TreeStore:
        """Prepare original Source groups without exposing a partial tree."""
        return Gtk.TreeStore(*self.model.mylist)

    @staticmethod
    def field(
        owner: Any,
        obj: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
        route: str = "direct",
        target: Any = None,
        available: bool = True,
    ) -> dict[str, Any]:
        """Describe an actual evidence field independently of its shared records."""
        return {
            "owner": owner,
            "object": obj,
            "path": path,
            "labels": labels,
            "trail": trail,
            "route": route,
            "target": target,
            "available": available,
            "handles": tuple(obj.get_citation_list()),
        }

    @staticmethod
    def missing(
        kind: str,
        handle: PrimaryObjectHandle | None,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
    ) -> dict[str, Any]:
        """Retain an unresolved traversal edge without inventing a primary object."""
        return {
            "missing": _("Unavailable %(type)s (%(handle)s)\nVisit: %(path)s")
            % {
                "type": _(kind),
                "handle": handle or _("No handle recorded"),
                "path": " → ".join(labels),
            },
            "path": path,
        }

    def attributes(
        self,
        owner: Any,
        obj: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
        route: str | None = None,
        target: Any = None,
        available: bool = True,
    ) -> Iterator[dict[str, Any]]:
        """Keep attributes inside references attached to their enclosing detail."""
        attributes = obj.get_attribute_list()
        values = tuple(deepcopy(item.serialize()) for item in attributes)
        kind = owner.__class__.__name__
        for index, attribute in enumerate(attributes):
            if route is not None:
                detail_route, detail_target = route, target
            elif kind == "Person":
                detail_route = "person"
                detail_target = PersonDetailTarget(
                    owner.handle, "attr_list", index, values
                )
            else:
                detail_route = "attribute"
                detail_target = RecordAttributeTarget(kind, owner.handle, index, values)
            context = labels + (
                _("Attribute %(position)d: %(type)s = %(value)s")
                % {
                    "position": index + 1,
                    "type": str(attribute.get_type()),
                    "value": attribute.get_value(),
                },
            )
            yield self.field(
                owner,
                attribute,
                path + ("attribute", index),
                context,
                trail,
                detail_route,
                detail_target,
                available,
            )

    def person_details(
        self,
        database: Any,
        person: Any,
        tab: str,
        label: str,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Capture names, addresses and associations in full native list order."""
        details = person_detail_objects(person, tab)
        values = tuple(deepcopy(item.serialize()) for item in details)
        for index, detail in enumerate(details):
            available = (
                tab != "person_ref_list"
                or self.record(database, "Person", detail.ref) is not None
            )
            target = PersonDetailTarget(person.handle, tab, index, values)
            context = labels + (
                _("%(detail)s %(position)d") % {"detail": label, "position": index + 1},
            )
            yield self.field(
                person,
                detail,
                path + (tab, index),
                context,
                trail,
                "person",
                target,
                available,
            )

    def mediarefs(
        self,
        database: Any,
        owner: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Read reference-owned evidence before each repeated shared Media visit."""
        values = media_reference_snapshot(owner)
        kind = owner.__class__.__name__
        for index, reference in enumerate(owner.get_media_list()):
            media = self.record(database, "Media", reference.ref)
            target = MediaAttachmentTarget(kind, owner.handle, index, values)
            ref_path = path + ("media-reference", index, reference.ref)
            context = labels + (_("Media attachment %d") % (index + 1),)
            yield self.field(
                owner,
                reference,
                ref_path,
                context,
                trail,
                "media",
                target,
                media is not None,
            )
            yield from self.attributes(
                owner,
                reference,
                ref_path,
                context,
                trail,
                "media",
                target,
                media is not None,
            )
            linked_labels = context + (
                _("Media: %s")
                % (
                    self.identity(database, "Media", media)
                    if media is not None
                    else reference.ref or _("No handle recorded")
                ),
            )
            if media is None:
                yield self.missing("Media", reference.ref, ref_path, linked_labels)
            else:
                yield from self.media(
                    media,
                    ref_path + ("Media", media.handle),
                    linked_labels,
                    trail + (("Media", media),),
                )

    def media(
        self,
        media: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Preserve the Media widget's original direct-and-attribute scope."""
        yield self.field(
            media, media, path + ("direct",), labels + (_("Direct evidence"),), trail
        )
        yield from self.attributes(media, media, path, labels, trail)

    def eventrefs(
        self,
        database: Any,
        owner: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Generator[dict[str, Any], None, None]:
        """Include direct EventRef citations and every repeated role and visit."""
        values = tuple(
            deepcopy(item.serialize()) for item in owner.get_event_ref_list()
        )
        for index, reference in enumerate(owner.get_event_ref_list()):
            event = self.record(database, "Event", reference.ref)
            target = EventParticipation.capture(owner, index, values)
            ref_path = path + ("event-reference", index, reference.ref)
            context = labels + (
                _("Event participation %(position)d: %(role)s")
                % {"position": index + 1, "role": str(reference.get_role())},
            )
            yield self.field(
                owner,
                reference,
                ref_path,
                context,
                trail,
                "participation",
                target,
                event is not None,
            )
            yield from self.attributes(
                owner,
                reference,
                ref_path,
                context,
                trail,
                "participation",
                target,
                event is not None,
            )
            linked_labels = context + (
                _("Event: %s")
                % (
                    self.identity(database, "Event", event)
                    if event is not None
                    else reference.ref or _("No handle recorded")
                ),
            )
            if event is None:
                yield self.missing("Event", reference.ref, ref_path, linked_labels)
            else:
                yield from self.event(
                    database,
                    event,
                    ref_path + ("Event", event.handle),
                    linked_labels,
                    trail + (("Event", event),),
                )

    def event(
        self,
        database: Any,
        event: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Retain Event facts, attributes, media and its original Place evidence scope."""
        yield self.field(
            event, event, path + ("direct",), labels + (_("Direct evidence"),), trail
        )
        yield from self.attributes(event, event, path, labels, trail)
        yield from self.mediarefs(database, event, path, labels, trail)
        handle = event.get_place_handle()
        if handle:
            place = self.record(database, "Place", handle)
            context = labels + (
                _("Event Place: %s")
                % (
                    self.identity(database, "Place", place)
                    if place is not None
                    else handle
                ),
            )
            if place is None:
                yield self.missing("Place", handle, path + ("place", handle), context)
            else:
                yield from self.place(
                    database,
                    place,
                    path + ("place", handle),
                    context,
                    trail + (("Place", place),),
                )

    def place(
        self,
        database: Any,
        place: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Limit Place traversal to its original direct evidence and Media visits."""
        yield self.field(
            place, place, path + ("direct",), labels + (_("Direct evidence"),), trail
        )
        yield from self.mediarefs(database, place, path, labels, trail)

    def ordinances(
        self,
        database: Any,
        owner: Any,
        path: tuple[Any, ...],
        labels: tuple[str, ...],
        trail: tuple[tuple[str, Any], ...],
    ) -> Iterator[dict[str, Any]]:
        """Keep each LDS detail's evidence and its Place traversal distinct."""
        details = owner.get_lds_ord_list()
        values = tuple(deepcopy(item.serialize()) for item in details)
        kind = owner.__class__.__name__
        for index, detail in enumerate(details):
            target: PersonDetailTarget | RecordDetailTarget
            if kind == "Person":
                route = "person"
                target = PersonDetailTarget(owner.handle, "lds_list", index, values)
            else:
                route = "ordinance"
                target = RecordDetailTarget(
                    kind, owner.handle, "ordinances", index, values
                )
            detail_path = path + ("ordinance", index)
            context = labels + (_("LDS ordinance %d") % (index + 1),)
            yield self.field(owner, detail, detail_path, context, trail, route, target)
            handle = detail.get_place_handle()
            if handle:
                place = self.record(database, "Place", handle)
                place_context = context + (
                    _("Ordinance Place: %s")
                    % (
                        self.identity(database, "Place", place)
                        if place is not None
                        else handle
                    ),
                )
                if place is None:
                    yield self.missing(
                        "Place", handle, detail_path + ("place", handle), place_context
                    )
                else:
                    yield from self.place(
                        database,
                        place,
                        detail_path + ("place", handle),
                        place_context,
                        trail + (("Place", place),),
                    )

    def visits(self, database: Any, root: Any) -> Generator[dict[str, Any], None, None]:
        """Use one traversal for complete reading and native tab visibility."""
        if root is None:
            return
        kind = self.root_kind
        path = (kind, root.handle)
        labels = (self.identity(database, kind, root),)
        trail = ((kind, root),)
        if kind == "Media":
            yield from self.media(root, path, labels, trail)
            return
        if kind == "Event":
            yield from self.event(database, root, path, labels, trail)
            return
        if kind == "Place":
            yield from self.place(database, root, path, labels, trail)
            return
        yield self.field(
            root, root, path + ("direct",), labels + (_("Direct evidence"),), trail
        )
        yield from self.eventrefs(database, root, path, labels, trail)
        if kind == "Person":
            for index, handle in enumerate(root.get_family_handle_list()):
                family = self.record(database, "Family", handle)
                family_path = path + ("family", index, handle)
                context = labels + (
                    _("Family-list occurrence %(position)d: %(family)s")
                    % {
                        "position": index + 1,
                        "family": (
                            self.identity(database, "Family", family)
                            if family is not None
                            else handle or _("No handle recorded")
                        ),
                    },
                )
                if family is None:
                    yield self.missing("Family", handle, family_path, context)
                else:
                    yield from self.eventrefs(
                        database,
                        family,
                        family_path,
                        context,
                        trail + (("Family", family),),
                    )
            yield from self.person_details(
                database, root, "name_list", _("Name"), path, labels, trail
            )
        yield from self.attributes(root, root, path, labels, trail)
        if kind == "Person":
            yield from self.person_details(
                database, root, "addr_list", _("Address"), path, labels, trail
            )
        yield from self.mediarefs(database, root, path, labels, trail)
        if kind == "Person":
            yield from self.person_details(
                database, root, "person_ref_list", _("Association"), path, labels, trail
            )
        yield from self.ordinances(database, root, path, labels, trail)

    def owner_target(
        self, run: dict[str, Any], kind: str, owner: Any
    ) -> dict[str, Any]:
        """Share copied primary signatures without deduplicating evidence visits."""
        key = kind, owner.handle
        if key not in run["owner_cache"]:
            run["owner_cache"][key] = self.capture_owner(run, kind, owner, None)
        return run["owner_cache"][key]

    def read_rows(self, run: dict[str, Any], root: Any) -> Iterator[None]:
        """Stage every visit and its provenance under the original Source groups."""
        run["source_nodes"] = {}
        run["source_entries"] = {}
        run["owner_cache"] = {}
        run["root_owner"] = None
        if root is None:
            return
        run["root_owner"] = self.owner_target(run, self.root_kind, root)
        for visit in self.visits(self.db, root):
            if "missing" in visit:
                run["missing_owners"].append(visit["missing"])
                yield None
                continue
            lineage = tuple(
                self.owner_target(run, kind, owner) for kind, owner in visit["trail"]
            )
            owner = lineage[-1]
            handles = visit["handles"]
            for index, handle in enumerate(handles):
                self.append_citation(run, visit, lineage, owner, handles, index, handle)
                yield None
            yield None

    def append_citation(
        self,
        run: dict[str, Any],
        visit: dict[str, Any],
        lineage: tuple[dict[str, Any], ...],
        owner: dict[str, Any],
        handles: tuple[CitationHandle, ...],
        index: int,
        handle: CitationHandle,
    ) -> None:
        """Retain unavailable shared records and exact owned evidence occurrences."""
        citation = self.record(self.db, "Citation", handle)
        source_handle = (
            citation.get_reference_handle() if citation is not None else None
        )
        source = self.record(self.db, "Source", source_handle)
        citation_signature = (
            deepcopy(citation.serialize()) if citation is not None else None
        )
        source_signature = deepcopy(source.serialize()) if source is not None else None
        group_key = (
            ("Source", source_handle)
            if citation is not None
            else ("Unavailable Citation", handle)
        )
        if group_key not in run["source_nodes"]:
            if source is not None:
                title = source.get_title()
            elif citation is not None:
                title = _("Unavailable Source (%s)") % (
                    source_handle or _("No handle recorded")
                )
            else:
                title = _("Unavailable Citation (%s)") % (
                    handle or _("No handle recorded")
                )
            group = {
                "snapshot": run,
                "key": group_key,
                "kind": "Source",
                "handle": source_handle,
                "record_signature": source_signature,
                "source_signature": source_signature,
                "evidence_signature": None,
                "owner": run["root_owner"],
                "lineage": (run["root_owner"],),
                "target": None,
                "route": None,
                "count": 0,
                "detail": "",
            }
            node = run["model"].append(
                None,
                [
                    source_handle or "",
                    title,
                    "",
                    "",
                    source.get_author() if source is not None else "",
                    source.get_publication_info() if source is not None else "",
                    group,
                ],
            )
            run["source_nodes"][group_key] = node
            run["source_entries"][group_key] = group
            run["rows"][group_key] = node
        group = run["source_entries"][group_key]
        group["count"] += 1
        group["detail"] = _(
            "Reading root: %(root)s\nShared Source handle: %(handle)s\n"
            "Citation visits in this group: %(count)d\n"
            "Select a Citation row to inspect its actual evidence owner."
        ) % {
            "root": run["root_label"],
            "handle": source_handle or _("Unavailable"),
            "count": group["count"],
        }
        target = visit["target"]
        if visit["route"] == "direct":
            target = EvidenceAttachmentTarget(
                owner["kind"], owner["handle"], "Citation", index, handles
            )
        entry = {
            "snapshot": run,
            "kind": "Citation",
            "handle": handle,
            "owner": owner,
            "lineage": lineage,
            "key": ("visit",) + visit["path"] + (index, handle),
            "record_signature": citation_signature,
            "source_handle": source_handle,
            "source_signature": source_signature,
            "target": target,
            "route": visit["route"],
            "detail_available": visit["available"],
            "evidence_signature": deepcopy(visit["object"].serialize()),
            "handles": handles,
            "index": index,
        }
        lines = [
            _("Reading root: %s") % run["root_label"],
            _("Evidence visit: %s") % " → ".join(visit["labels"]),
            _(
                "True primary owner: %(owner)s\nOwner type: %(type)s\nOwner handle: %(handle)s"
            )
            % {
                "owner": owner["label"],
                "type": _(owner["kind"]),
                "handle": owner["handle"],
            },
            _("Citation position in this evidence field: %(position)d of %(total)d")
            % {"position": index + 1, "total": len(handles)},
            _("Citation handle: %s") % (handle or _("No handle recorded")),
            _("Source handle: %s") % (source_handle or _("Unavailable")),
        ]
        if visit["object"].get_privacy():
            lines.append(_("This evidence-owning record or detail is private."))
        if citation is None:
            lines.append(
                _(
                    "The shared Citation is unavailable. Its owned attachment remains recorded."
                )
            )
        else:
            lines.append(
                _("Citation: %s") % self.identity(self.db, "Citation", citation)
            )
            if source is None:
                lines.append(
                    _(
                        "The shared Source is unavailable. Citation and reference-owned evidence remain recorded."
                    )
                )
        if visit["route"] == "direct":
            lines.append(
                _(
                    "Direct attachment maintenance is staged in the native owner editor. Save that owner to accept changes; removing an attachment keeps the shared Citation."
                )
            )
        else:
            lines.append(
                _(
                    "Edit owning detail opens the exact enclosing native detail. For a nested attribute, use the recorded attribute position shown in the visit path. Save the owning record to accept detail changes."
                )
            )
        if not visit["available"]:
            lines.append(
                _(
                    "The linked record required by the native detail editor is unavailable. Open the evidence owner to inspect the retained reference."
                )
            )
        entry["detail"] = "\n".join(lines)
        date = get_date(citation) if citation is not None else _("Unavailable")
        page = (
            (citation.get_page() or _("<No Volume/Page>"))
            if citation is not None
            else ""
        )
        values = [
            handle or "",
            date,
            page,
            confidence_text(citation) if citation is not None else "",
            "",
            "",
        ]
        node = run["model"].append(run["source_nodes"][group_key], values + [entry])
        run["rows"][entry["key"]] = node
        run["count"] += 1
        if citation is None or source is None:
            run["missing"] += 1

    def selection_signature(self, entry: dict[str, Any]) -> Any:
        """Restore only the same unchanged evidence visit and shared records."""
        return (
            entry["record_signature"],
            entry["source_signature"],
            entry["evidence_signature"],
            tuple(owner["signature"] for owner in entry["lineage"]),
        )

    def publish_content(self, run: dict[str, Any]) -> None:
        """Keep the original expanded Source groups after complete publication."""
        self.source_nodes = run["source_nodes"]
        self.tree.expand_all()

    def retire_content(self) -> None:
        """Release grouped identities when the originating tree retires."""
        self.source_nodes = {}

    def retire_results(self) -> None:
        """Erase grouped metadata as well as the shared retained table."""
        snapshot = self._snapshot
        if snapshot is not None:
            snapshot.get("source_entries", {}).clear()
            snapshot.get("source_nodes", {}).clear()
            snapshot.get("owner_cache", {}).clear()
            snapshot["root_owner"] = None
        super().retire_results()

    def update_actions(self) -> None:
        """Keep Source activation explicit beside shared Citation editing."""
        super().update_actions()
        if hasattr(self, "edit_button"):
            entry = self.selected()
            self.edit_button.set_label(
                _("Edit shared Source")
                if entry is not None and entry["kind"] == "Source"
                else self.edit_label
            )

    def dispatch(
        self,
        manager: Any,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
        operation: str,
        target: dict[str, Any],
    ) -> str:
        """Recheck the full owning primary path before exact native dispatch."""
        if entry is not None:
            for ancestor in entry["lineage"]:
                if self.fresh_owner(snapshot, ancestor) is None:
                    return _(
                        "An owner on this evidence visit changed. Refresh the complete reading."
                    )
        if operation == "record" and entry is not None:
            record = self.record(snapshot["db"], entry["kind"], entry["handle"])
            if record is None or record.serialize() != entry["record_signature"]:
                return _(
                    "The shared record changed or is unavailable. Refresh the reading."
                )
            if entry["kind"] == "Source":
                EditSource(self.dbstate, self.uistate, [], record)
            else:
                source = self.record(snapshot["db"], "Source", entry["source_handle"])
                signature = source.serialize() if source is not None else None
                if signature != entry["source_signature"]:
                    return _("The Citation's Source changed. Refresh the reading.")
                EditCitation(self.dbstate, self.uistate, [], record)
            return ""
        if operation == "detail" and entry is not None:
            if not entry["detail_available"]:
                return _(
                    "The linked record required by this native detail editor is unavailable."
                )
            route, detail = entry["route"], entry["target"]
            if route == "person":
                return edit_person_detail(manager, snapshot["db"], detail)
            if route == "attribute":
                return edit_record_attribute(
                    manager, snapshot["db"], detail.kind, detail.owner_handle, detail
                )
            if route == "participation":
                return edit_participation(manager, snapshot["db"], detail)
            if route == "media":
                return edit_media_attachment(manager, snapshot["db"], detail)
            if route == "ordinance":
                return maintain_record_detail(
                    manager,
                    snapshot["db"],
                    detail.kind,
                    detail.owner_handle,
                    detail.category,
                    "edit",
                    detail,
                )
        if (
            operation in ("attachment-edit", "remove", "up", "down")
            and entry is not None
        ):
            if entry["route"] != "direct":
                return _(
                    "This Citation belongs to a secondary detail. Edit that detail in its native owner."
                )
            action = "edit" if operation == "attachment-edit" else operation
            return maintain_evidence_attachment(
                manager, snapshot["db"], entry["target"], action
            )
        if operation in ("create", "reuse"):
            return add_record_evidence(
                manager,
                snapshot["db"],
                target["kind"],
                target["handle"],
                "Citation",
                operation == "reuse",
            )
        return super().dispatch(manager, snapshot, entry, operation, target)

    def build_menu(self) -> Gtk.Menu:
        """Separate shared editing, owning details and direct attachment actions."""
        if self._menu is not None:
            self._menu.destroy()
        menu = Gtk.Menu()
        self._menu = menu
        snapshot, entry = self._snapshot, self.selected()
        manager = self.uistate.viewmanager
        readable = bool(
            self.current(snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
        )
        writable = snapshot is not None and readable and not snapshot["db"].readonly
        if snapshot is not None:
            if entry is not None:
                label = (
                    _("Edit shared Source")
                    if entry["kind"] == "Source"
                    else self.edit_label
                )
                self.menu_item(
                    menu,
                    label,
                    snapshot,
                    entry,
                    "record",
                    readable and entry["record_signature"] is not None,
                )
                if entry["kind"] == "Citation":
                    source_entry = dict(
                        entry,
                        kind="Source",
                        handle=entry["source_handle"],
                        record_signature=entry["source_signature"],
                    )
                    self.menu_item(
                        menu,
                        _("Edit shared Source"),
                        snapshot,
                        source_entry,
                        "record",
                        readable and entry["source_signature"] is not None,
                    )
                    self.menu_item(
                        menu,
                        _("Open evidence owner"),
                        snapshot,
                        entry,
                        "owner",
                        readable,
                    )
                    if entry["route"] == "direct":
                        for label, operation, available in (
                            (
                                _("Edit direct attachment"),
                                "attachment-edit",
                                entry["record_signature"] is not None,
                            ),
                            (_("Remove attachment from owner"), "remove", True),
                            (_("Move attachment earlier"), "up", entry["index"] > 0),
                            (
                                _("Move attachment later"),
                                "down",
                                entry["index"] + 1 < len(entry["handles"]),
                            ),
                        ):
                            self.menu_item(
                                menu,
                                label,
                                snapshot,
                                entry,
                                operation,
                                writable and available,
                            )
                    else:
                        self.menu_item(
                            menu,
                            _("Edit owning detail"),
                            snapshot,
                            entry,
                            "detail",
                            writable and entry["detail_available"],
                        )
                menu.append(Gtk.SeparatorMenuItem())
            self.add_menu_actions(menu, snapshot, entry)
        menu.show_all()
        return menu

    def add_menu_actions(
        self,
        menu: Gtk.Menu,
        snapshot: dict[str, Any],
        entry: dict[str, Any] | None,
    ) -> None:
        """Offer direct creation/reuse even for an empty reading root."""
        manager = self.uistate.viewmanager
        writable = bool(
            self.current(snapshot)
            and manager is not None
            and manager.hpane.get_sensitive()
            and not snapshot["db"].readonly
        )
        owners = [snapshot["root_owner"]] if snapshot["root_owner"] is not None else []
        if (
            entry is not None
            and entry["kind"] == "Citation"
            and entry["owner"] not in owners
        ):
            owners.append(entry["owner"])
        for owner in owners:
            for label, operation in (
                (_("Create direct Citation for %s"), "create"),
                (_("Reuse Citation directly on %s"), "reuse"),
            ):
                self.menu_item(
                    menu,
                    label % owner["label"],
                    snapshot,
                    None,
                    operation,
                    writable,
                    owner,
                )

    @staticmethod
    def has_visits(reader: Generator[dict[str, Any], None, None]) -> bool:
        """Close early visibility traversal without losing direct reference evidence."""
        try:
            return any(visit.get("handles") for visit in reader)
        finally:
            reader.close()

    def get_has_data(self, root: Any) -> bool:
        """Use the displayed traversal, including unavailable Citation handles."""
        return self.has_visits(self.visits(self.dbstate.db, root))

    def check_citations(self, obj: Any) -> bool:
        """Keep native direct-field presence tolerant of unavailable owners."""
        return obj is not None and bool(obj.get_citation_list())

    def check_eventref_citations(self, obj: Any) -> bool:
        """Use rendered EventRef traversal, including its direct Citation list."""
        if obj is None:
            return False
        kind = obj.__class__.__name__
        return self.has_visits(
            self.eventrefs(self.dbstate.db, obj, (), (), ((kind, obj),))
        )


# -------------------------------------------------------------------------
# PersonCitations
# -------------------------------------------------------------------------
class PersonCitations(Citations):
    """Read original Person and own-Family evidence paths without collapsing visits."""

    root_kind = "Person"


# -------------------------------------------------------------------------
# EventCitations
# -------------------------------------------------------------------------
class EventCitations(Citations):
    """Read the original Event, Media and Place evidence scope."""

    root_kind = "Event"


# -------------------------------------------------------------------------
# FamilyCitations
# -------------------------------------------------------------------------
class FamilyCitations(Citations):
    """Read the original Family-owned evidence scope."""

    root_kind = "Family"


# -------------------------------------------------------------------------
# PlaceCitations
# -------------------------------------------------------------------------
class PlaceCitations(Citations):
    """Read the original Place and attached Media evidence scope."""

    root_kind = "Place"


# -------------------------------------------------------------------------
# MediaCitations
# -------------------------------------------------------------------------
class MediaCitations(Citations):
    """Read the original Media direct-and-attribute evidence scope."""

    root_kind = "Media"
