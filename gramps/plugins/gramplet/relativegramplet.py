# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009  Douglas S. Blank <doug.blank@gmail.com>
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

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Generator
from copy import deepcopy
import logging
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gdk, GLib, Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import WindowActiveError
from gramps.gen.types import FamilyHandle, PersonHandle
from gramps.gui.utils import edit_object, is_right_click
from gramps.gui.widgets.grampletpane import LinkTag
from gramps.gui.widgets.undoablebuffer import UndoableBuffer
from gramps.plugins.gramplet.lineage import LineageGramplet

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# RelativesGramplet
# -------------------------------------------------------------------------
class RelativesGramplet(LineageGramplet):
    """Retain complete immediate-family readings and exact recorded occurrences."""

    def init(self) -> None:
        """Keep the original clickable summary beside optional keyboard reading."""
        self._last_navigation: tuple[dict[str, Any], dict[str, Any]] | None = None
        self._position_source = 0
        super().init()
        box = self.gui.WIDGET
        box.remove(self.view)
        self.occurrence_panel = Gtk.Expander(label=_("Exact family occurrences"))
        self.occurrence_panel.add(self.view)
        box.pack_start(self.gui.textview, True, True, 0)
        box.reorder_child(self.gui.textview, 2)
        box.pack_start(self.occurrence_panel, True, True, 0)
        self.view.get_columns()[0].set_title(_("Relative occurrence"))
        self.view.get_columns()[1].set_visible(False)
        self.view.get_accessible().set_name(
            _("Exact recorded immediate-family occurrences")
        )
        self.refresh_button.set_label(_("Refresh relatives"))
        self.status.set_text(_("Choose a Person in an open tree to read relatives."))
        self.set_tooltip(
            _("Click name to make person active\n")
            + _("Right-click name to edit person")
        )
        self.set_text(_("No Family Tree loaded."))
        self.gui.textview.connect("button-press-event", self.cb_summary_click)
        box.show_all()

    def get_has_data(self, active_handle: PersonHandle | None) -> bool:
        """Retain all partner and parent Family presence for the active Person."""
        if not self.dbstate.is_open():
            return False
        person = self.record(self.dbstate.db, "Person", active_handle)
        return bool(
            person is not None
            and (
                person.get_family_handle_list()
                or person.get_parent_family_handle_list()
            )
        )

    @staticmethod
    def child_detail(reference: Any, position: int) -> str:
        """Explain one literal saved ChildRef without inferring a relationship."""
        return _(
            "ChildRef position %(position)d (one-based): paternal %(paternal)s; maternal %(maternal)s; private %(private)s; %(citations)d citations; %(notes)d notes."
        ) % {
            "position": position + 1,
            "paternal": str(reference.get_father_relation()),
            "maternal": str(reference.get_mother_relation()),
            "private": _("Yes") if reference.get_privacy() else _("No"),
            "citations": len(reference.get_citation_list()),
            "notes": len(reference.get_note_list()),
        }

    @staticmethod
    def stage_text(run: dict[str, Any], text: str) -> None:
        """Prepare native text offscreen without changing the complete summary."""
        run["buffer"].insert(run["buffer"].get_end_iter(), text)

    def append_occurrence(
        self,
        run: dict[str, Any],
        key: tuple[Any, ...],
        prefix: str,
        handle: PersonHandle | None,
        detail: str,
        family_handle: FamilyHandle | None,
        unknown: str,
        parent: Gtk.TreeIter | None = None,
        references: list[Any] | None = None,
    ) -> Gtk.TreeIter:
        """Capture a literal relative and its text/table occurrence together."""
        person = self.record(run["db"], "Person", handle)
        if person is not None:
            name = name_displayer.display(person)
            person_id = person.get_gramps_id()
        elif handle:
            name = _("Missing Person: %s") % handle
            person_id = ""
            run["missing"] += 1
        else:
            name, person_id = unknown, ""
        entry: dict[str, Any] = {
            "key": key,
            "detail": detail,
            "targets": {"Parent": run["root"]},
            "references": references or [],
        }
        if family_handle:
            entry["targets"]["Family"] = family_handle
        if person is not None:
            entry["targets"]["Person"] = handle
            entry["detail"] += "\n" + _(
                "Relative: %(name)s [%(id)s]\nPerson handle: %(handle)s"
            ) % {"name": name, "id": person_id, "handle": handle}
        elif handle:
            entry["detail"] += "\n" + _(
                "The saved Person reference is unavailable. No replacement is inferred."
            )
        else:
            entry["detail"] += "\n" + _("No Person is recorded in this slot.")
        label = prefix + name
        node = run["model"].append(
            parent, [label, "", "", entry["detail"], handle or "", entry]
        )
        run["nodes"][key] = node
        run["entries"][key] = entry
        run["count"] += 1
        self.stage_text(run, prefix)
        offset = run["buffer"].get_char_count()
        self.stage_text(run, name)
        if person is not None:
            tag = LinkTag(run["buffer"])
            run["buffer"].apply_tag(
                tag,
                run["buffer"].get_iter_at_offset(offset),
                run["buffer"].get_end_iter(),
            )
            run["tags"].append((tag, "RelativeOccurrence", key, detail))
        self.stage_text(run, "\n")
        return node

    def read_tree(self, run: dict[str, Any]) -> Generator[None, None, None]:
        """Read all immediate Families/ChildRefs in original native order."""
        run["buffer"] = UndoableBuffer()
        run["tags"] = []
        run["entries"] = {}
        if not run["root"]:
            return
        active = self.record(run["db"], "Person", run["root"])
        yield None
        if active is None:
            self.stage_text(
                run, _("The captured active Person is unavailable: %s") % run["root"]
            )
            run["missing"] += 1
            return
        name = name_displayer.display(active)
        run["root_label"] = "%s [%s]" % (name, active.get_gramps_id())
        self.stage_text(run, _("Active person: %s") % name + "\n\n")
        root_key = ("root", run["root"])
        for family_position, family_handle in enumerate(
            active.get_family_handle_list()
        ):
            family_number = family_position + 1
            family = self.record(run["db"], "Family", family_handle)
            yield None
            family_key = (root_key, "partner-family", family_position, family_handle)
            if family is None:
                self.append_occurrence(
                    run,
                    family_key,
                    "",
                    None,
                    _(
                        "Partner-Family position %(position)d refers to unavailable Family %(handle)s. Its occurrence is retained; no partner or child is invented."
                    )
                    % {"position": family_number, "handle": family_handle},
                    None,
                    _("%(number)d. Missing Family: %(handle)s")
                    % {"number": family_number, "handle": family_handle},
                )
                run["missing"] += 1
                yield None
                continue
            detail = _(
                "Partner-Family occurrence %(position)d\nFamily: [%(id)s]\nFamily handle: %(handle)s\nSaved Family relationship: %(relationship)s"
            ) % {
                "position": family_number,
                "id": family.get_gramps_id(),
                "handle": family_handle,
                "relationship": str(family.get_relationship()),
            }
            slot = "mother" if active.handle == family.get_father_handle() else "father"
            spouse_handle = (
                family.get_mother_handle()
                if slot == "mother"
                else family.get_father_handle()
            )
            prefix = (
                _("%(count)d. %(relation)s: ")
                % {"count": family_number, "relation": family.get_relationship()}
                if spouse_handle
                else _("%d. Partner: ") % family_number
            )
            partner = self.append_occurrence(
                run,
                (family_key, "partner", slot, spouse_handle),
                prefix,
                spouse_handle,
                detail
                + "\n"
                + _(
                    "The original partner rule selects the mother slot when the active Person occupies the father slot; otherwise it selects the father slot."
                ),
                family_handle,
                _("Not known"),
            )
            yield None
            for child_position, child_ref in enumerate(family.get_child_ref_list()):
                signature = deepcopy(child_ref.serialize())
                key = (
                    family_key,
                    "child",
                    child_position,
                    child_ref.ref,
                    repr(signature),
                )
                self.append_occurrence(
                    run,
                    key,
                    "   %d.%-3d: " % (family_number, child_position + 1),
                    child_ref.ref,
                    detail + "\n" + self.child_detail(child_ref, child_position),
                    family_handle,
                    _("Missing child reference"),
                    parent=partner,
                    references=[(child_position, signature)],
                )
                yield None
        self.stage_text(run, "\n" + _("Parents:") + "\n")
        for family_position, family_handle in enumerate(
            active.get_parent_family_handle_list()
        ):
            family_number = family_position + 1
            family = self.record(run["db"], "Family", family_handle)
            yield None
            family_key = (root_key, "parent-family", family_position, family_handle)
            if family is None:
                self.append_occurrence(
                    run,
                    family_key,
                    "",
                    None,
                    _(
                        "Parent-Family position %(position)d refers to unavailable Family %(handle)s. No maternal, paternal or biological relationship is inferred."
                    )
                    % {"position": family_number, "handle": family_handle},
                    None,
                    _("%(number)d. Missing parent Family: %(handle)s")
                    % {"number": family_number, "handle": family_handle},
                )
                run["missing"] += 1
                yield None
                continue
            references = []
            for position, reference in enumerate(family.get_child_ref_list()):
                if reference.ref == active.handle:
                    references.append(
                        (
                            position,
                            deepcopy(reference.serialize()),
                            self.child_detail(reference, position),
                        )
                    )
                yield None
            detail = _(
                "Parent-Family occurrence %(position)d\nFamily: [%(id)s]\nFamily handle: %(handle)s\nAll parent Families remain included, without a biological or main-Family-only restriction."
            ) % {
                "position": family_number,
                "id": family.get_gramps_id(),
                "handle": family_handle,
            }
            if references:
                detail += "\n" + "\n".join(item[2] for item in references)
                if len(references) > 1:
                    detail += "\n" + _(
                        "Several ChildRefs match the active Person. Every saved occurrence is listed; no single one is silently selected."
                    )
            else:
                detail += "\n" + _(
                    "No matching ChildRef exists for the active Person. This saved parent-Family path does not establish a biological relationship."
                )
            signatures = tuple(
                (position, repr(signature)) for position, signature, _text in references
            )
            for slot, handle, prefix in (
                (
                    "mother",
                    family.get_mother_handle(),
                    _("   %d.a Mother: ") % family_number,
                ),
                (
                    "father",
                    family.get_father_handle(),
                    _("   %d.b Father: ") % family_number,
                ),
            ):
                parent_key = (family_key, slot, handle, signatures)
                self.append_occurrence(
                    run,
                    parent_key,
                    prefix,
                    handle,
                    detail
                    + "\n"
                    + _("Recorded parent slot: %s")
                    % (_("Mother") if slot == "mother" else _("Father")),
                    family_handle,
                    _("Unknown"),
                    references=references,
                )
                yield None

    def publish(self, run: dict[str, Any]) -> None:
        """Swap the complete native text/table together and retain reading position."""
        if self._run is not run or not self.current(run):
            return
        old = self._snapshot
        same_root = (
            old is not None and old["db"] is run["db"] and old["root"] == run["root"]
        )
        position = (
            self.gui.get_container_widget().get_vadjustment().get_value()
            if same_root
            else 0
        )
        super().publish(run)
        self.gui.buffer = run["buffer"]
        self.gui.textview.set_buffer(run["buffer"])
        self.gui._tags = run["tags"]
        self.gui.text_length = run["buffer"].get_char_count()
        self.set_has_data(run["count"] > 0)
        self.status.set_text(
            _(
                "Complete relatives: %(count)d exact occurrences; %(missing)d unavailable records. Original family ordering and gestures remain."
            )
            % {"count": run["count"], "missing": run["missing"]}
            if run["root"]
            else _("Choose a Person to read relatives.")
        )
        if self._position_source:
            GLib.source_remove(self._position_source)
        self._position_source = GLib.idle_add(self.cb_restore_position, run, position)

    def cb_restore_position(self, snapshot: dict[str, Any], position: float) -> bool:
        """Restore only the surviving same-root complete reading's scroll position."""
        self._position_source = 0
        if not self._closed and self._snapshot is snapshot:
            adjustment = self.gui.get_container_widget().get_vadjustment()
            adjustment.set_value(
                max(
                    adjustment.get_lower(),
                    min(position, adjustment.get_upper() - adjustment.get_page_size()),
                )
            )
        return False

    def active_changed(self, handle: PersonHandle | None) -> None:
        """Retire previous-root actions without confusing navigation with a save."""
        if not self._closed:
            self.update()

    def gesture_current(self, snapshot: dict[str, Any] | None) -> bool:
        """Keep a just-clicked exact native gesture bound across root navigation."""
        return bool(
            snapshot is not None
            and not self._closed
            and self.dbstate.is_open()
            and snapshot["db"] is self.dbstate.db
            and snapshot["db"].is_open()
            and snapshot["revision"] == self._revision
            and not self.uistate.busy
        )

    def cb_summary_click(self, view: Gtk.TextView, event: Any) -> bool:
        """Retain single-click activation, double/right-click exact Person editing."""
        if (
            event.button == 1
            and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
            and self._last_navigation is not None
        ):
            previous, previous_entry = self._last_navigation
            handle = previous_entry["targets"].get("Person")
            if (
                handle
                and self.gesture_current(previous)
                and self.get_active("Person") == handle
            ):
                self.open_gesture_person(previous, previous_entry)
            return True
        location = view.window_to_buffer_coords(
            Gtk.TextWindowType.TEXT, int(event.x), int(event.y)
        )
        iterator = view.get_iter_at_location(*location)
        if isinstance(iterator, tuple):
            iterator = iterator[1]
        for tag, link_type, key, _tooltip in self.gui._tags:
            if link_type != "RelativeOccurrence" or not iterator.has_tag(tag):
                continue
            snapshot = self._snapshot
            entry = snapshot["entries"].get(key) if snapshot is not None else None
            if (
                snapshot is None
                or entry is None
                or not self.current(snapshot)
                or self.uistate.busy
            ):
                return True
            handle = entry["targets"].get("Person")
            if handle is None:
                return True
            if is_right_click(event) or (
                event.button == 1 and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
            ):
                self.open_gesture_person(snapshot, entry)
            elif event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
                if self.record(snapshot["db"], "Person", handle) is not None:
                    self._last_navigation = (snapshot, entry)
                    self.set_active("Person", handle)
            return True
        return False

    def open_gesture_person(
        self, snapshot: dict[str, Any], entry: dict[str, Any]
    ) -> None:
        """Route the captured gesture through the original exact native editor."""
        if not self.gesture_current(snapshot):
            return
        handle = entry["targets"].get("Person")
        if not handle:
            return
        try:
            if self.record(snapshot["db"], "Person", handle) is not None:
                edit_object(self.dbstate, self.uistate, "Person", handle)
        except WindowActiveError:
            return
        except Exception:
            LOG.warning("Could not open the exact captured relative")
            self._last_navigation = None
            self.cb_saved_records()
            self.status.set_text(
                _(
                    "The exact relative could not open. Captured relatives remain readable; refresh before trying again."
                )
            )

    def retire_results(self) -> None:
        """Erase retained text/link provenance alongside tree-owned readers."""
        if self._position_source:
            GLib.source_remove(self._position_source)
            self._position_source = 0
        self._last_navigation = None
        snapshot = self._snapshot
        super().retire_results()
        if snapshot is not None:
            snapshot["buffer"].set_text("")
            snapshot["tags"].clear()
            snapshot["entries"].clear()
        self.clear_text()
