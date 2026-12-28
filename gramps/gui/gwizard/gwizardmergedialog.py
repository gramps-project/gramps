#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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

"""
Modal merge dialog for GWizard.

Shows the incoming GEDCOM file on the left and the current family tree
(destination) on the right, with a per-field arrow button (=>) between
them for any data that does not match exactly. Clicking Apply runs the
gen-side GedGWizard._apply for the collected field resolutions.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
import os
import re
from collections.abc import Iterable
from typing import Any

# -------------------------------------------------------------------------
#
# GTK/Gnome modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.lib import EventType, Person
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.constfunc import has_display
from gramps.gen.display.name import displayer as name_displayer
from gramps.gen.errors import HandleError
from gramps.gen.types import (
    CitationHandle,
    EventHandle,
    MediaHandle,
    NoteHandle,
    PersonHandle,
    RepositoryHandle,
    SourceHandle,
)
from gramps.gui.gwizard.gwizard_filemerge_widgets import (
    ask_copyable_question,
    show_copyable_error,
)
from gramps.gen.gwizard.gwizardgedcom import (
    EXTRA_KINDS,
    GedGWizard,
    extra_items,
    extra_label,
    extra_text,
    format_link_preview,
    format_link_summary,
    pair_extra_items,
)
from gramps.gen.gwizard.gwizard_filemerge_events import (
    adds_nothing,
    event_kind,
    pair_events,
)
from gramps.gen.gwizard.gwizard_filemerge_media import media_handles_of, media_note
from gramps.gen.gwizard.gwizard_base import (
    is_empty_event,
    safe_get_event,
    safe_get_family,
    safe_get_person,
    safe_get_place,
    safe_get_repository,
    safe_get_source,
    vital_event_ref,
    surname_prefix_text,
    surname_text,
    SourceMatcher,
    compare_date_specificity,
    compare_place_specificity,
)
from gramps.gen.gwizard.gwizard_filemerge_recordscan import (
    other_given_names,
    split_given_names,
)
from gramps.gui.dialog import WarningDialog
from gramps.gui.gwizard.gwizard_filemerge_launcher import truncate_display_name

try:
    from gramps.gen.fs.utils.attributes import get_fsftid
except ImportError:  # Gramps < 6.1 has no gramps.gen.fs package

    def get_fsftid(gr_obj: Any) -> str:
        """Return the ``_FSFTID`` attribute value, else ``""``."""
        if not gr_obj:
            return ""
        try:
            attrs = (
                gr_obj.get_attribute_list()
                if hasattr(gr_obj, "get_attribute_list")
                else getattr(gr_obj, "attribute_list", []) or []
            )
        except Exception:
            return ""
        for attr in attrs or []:
            try:
                type_names = []
                attr_type = attr.get_type()
                for getter in ("xml_str", "__str__"):
                    try:
                        value = (
                            attr_type.xml_str()
                            if getter == "xml_str"
                            else str(attr_type)
                        )
                        if value:
                            type_names.append(str(value))
                    except Exception:
                        continue
                if "_FSFTID" in type_names:
                    return attr.get_value() or ""
            except Exception:
                continue
        return ""


# -------------------------------------------------------------------------
#
# Log
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(__name__)

# Section keys for GWizardMergeDialog(hidden_sections=...), in display order.
MERGE_SECTIONS = (
    "individual",
    "family_relations",
    "children",
    "events",
    "other",
    "families",
)

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# Module level helpers
#
# -------------------------------------------------------------------------
_DIFF_CSS_INSTALLED = False

# CSS class applied to both cells of a row whose values differ.
DIFF_STYLE_CLASS = "diff-line"

# Semi-transparent orange tint so differing values stand out on light and
# dark themes without requiring changes to core Gramps stylesheets.
DIFF_CSS_DATA = b"""
.diff-line {
  background-color: alpha(#ffa726, 0.30);
  border-radius: 3px;
}
"""


def missing_relative_names(
    gwizard: GedGWizard, source_handle: PersonHandle
) -> list[str]:
    """
    Return the names of the incoming person's parents, spouses and children
    who have nobody in the tree (those "add missing relatives" would add).
    """
    source_db = gwizard.context.get("source_db")
    names = []
    for handle in gwizard.missing_relatives(source_handle):
        person = safe_get_person(source_db, handle) if source_db else None
        if person is not None:
            names.append(name_displayer.display(person))
    return names


def ensure_diff_styles_installed() -> bool:
    """
    Install the custom CSS provider so the ``diff-line`` row tint applies.

    Rows whose values differ are tagged with the ``diff-line`` CSS class.
    Loading this directly via a Gtk.CssProvider keeps the dialog self-contained
    and independent of core Gramps stylesheets.

    :returns: True when the ``diff-line`` style was successfully installed
        for the default screen, False when there is no screen.
    """
    global _DIFF_CSS_INSTALLED
    if _DIFF_CSS_INSTALLED:
        return True

    if not has_display():
        return False

    screen = Gdk.Screen.get_default()
    if screen is None:
        return False

    try:
        provider = Gtk.CssProvider()
        provider.load_from_data(DIFF_CSS_DATA)
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    except Exception:  # pragma: no cover - depends on the GTK install
        LOG.warning("Unable to install diff styles", exc_info=True)
        return False

    _DIFF_CSS_INSTALLED = True
    return True


def create_diff_cell(markup: str, differs: bool, xalign: float) -> Gtk.Label:
    """
    Build one value cell of a merge dialog row.

    The ``diff-line`` CSS class is added when the two sides of the row
    differ, so the cell is tinted by the rule in ``data/gramps.css`` even
    when no push arrow applies (a value present on only one side).

    :param markup: Pango markup holding the cell text.
    :param differs: True when the two sides of the row differ.
    :param xalign: Horizontal alignment, 0.0 for the incoming side and
        1.0 for the current tree side.
    """
    cell = Gtk.Label()
    cell.set_markup(markup)
    cell.set_xalign(xalign)
    cell.set_halign(Gtk.Align.FILL)
    cell.set_hexpand(True)
    cell.set_line_wrap(True)
    cell.set_selectable(True)
    if differs:
        cell.get_style_context().add_class(DIFF_STYLE_CLASS)
    return cell


def field_values_differ(left_val: Any, right_val: Any) -> bool:
    """
    Return True when the two sides of a merge dialog row differ.

    ``None`` is treated as an empty string so that a value present on only
    one side is still reported as a difference.

    :param left_val: Value from the incoming GEDCOM (source) side.
    :param right_val: Value from the current family tree (target) side.
    """
    left_str = "" if left_val is None else str(left_val)
    right_str = "" if right_val is None else str(right_val)
    return left_str != right_str


_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_NOTE_MAX = 150


def _plain_text(text: str) -> str:
    """Return ``text`` without simple HTML tags and with collapsed whitespace."""
    return " ".join(_TAG_RE.sub("", text or "").split())


def citation_sources_summary(db: Any, obj: Any) -> str:
    """
    Return a compact list of source titles, authors, pages, repositories and notes.

    :param db: Database that owns the citations.
    :param obj: One object providing ``get_citation_list()``, or a list or
        tuple of such objects (a family and its marriage event, say).
    :returns: Compact citation summary entries joined with ``"; "``, or ''.
    """
    if obj is None:
        return ""
    objs = list(obj) if isinstance(obj, (list, tuple)) else [obj]

    summaries: list[str] = []
    for item in objs:
        if item is None or not hasattr(item, "get_citation_list"):
            continue
        for citation_handle in item.get_citation_list() or []:
            try:
                citation = db.get_citation_from_handle(citation_handle)
                if not citation:
                    continue
                source = safe_get_source(db, citation.get_reference_handle())
                if not source:
                    continue

                title = _plain_text(
                    source.get_title() or source.get_author() or source.gramps_id or ""
                ) or _("Untitled source")
                author = _plain_text(source.get_author() or "")

                if author and author.casefold() not in title.casefold():
                    lead = f"{author}, {title}"
                else:
                    lead = title

                page = _plain_text(citation.get_page())
                summary = f"{lead} ({_('page %s') % page})" if page else lead

                repos: list[str] = []
                if hasattr(source, "get_reporef_list"):
                    try:
                        raw_refs = source.get_reporef_list()
                        if isinstance(raw_refs, (list, tuple)):
                            for rr in raw_refs:
                                repo_handle = getattr(rr, "ref", None)
                                repo = safe_get_repository(db, repo_handle)
                                if repo and hasattr(repo, "get_name"):
                                    rname = _plain_text(repo.get_name())
                                    if (
                                        rname
                                        and rname not in repos
                                        and rname.casefold() not in summary.casefold()
                                    ):
                                        repos.append(rname)
                    except Exception:
                        pass

                if repos:
                    summary += " " + (_("via %s") % " / ".join(repos))

                notes: list[str] = []
                for note_handle in citation.get_note_list() or []:
                    note = db.get_note_from_handle(note_handle)
                    note_text = _plain_text(note.get()) if note else ""
                    if note_text:
                        if len(note_text) > _NOTE_MAX:
                            note_text = note_text[:_NOTE_MAX] + "..."
                        notes.append(note_text)
                if notes:
                    summary += " - " + " / ".join(notes)

                if summary not in summaries:
                    summaries.append(summary)
            except Exception:
                continue

    return "; ".join(summaries)


def sources_value(db: Any, obj: Any) -> str:
    """
    Return the source summary for ``obj``, ``none`` when it has no
    citations, or '' when there is no object on this side at all.
    """
    if obj is None:
        return ""
    return citation_sources_summary(db, obj) or _("none")


def sources_line(db: Any, obj: Any) -> str:
    """
    Return ``Sources: ...`` (``Sources: none`` when uncited) for an object
    or list of objects, or '' when there is nothing to attach sources to.
    """
    if obj is None:
        return ""
    if not isinstance(obj, (list, tuple)) and not hasattr(obj, "get_citation_list"):
        return ""
    return _("Sources: %s") % (citation_sources_summary(db, obj) or _("none"))


def known_first_name(incoming: str, person: Person) -> str:
    """
    Return what the Family Tree already has an incoming first name as, for a
    person whose own first name is another one: '"Peggy" (nickname)' when
    "Peggy Ann" comes in for a Margaret nicknamed Peggy. Return "" when the
    name is the person's own or is not in the tree.
    """
    words, _nicknames = split_given_names(incoming)
    if not words:
        return ""
    wanted = words[0].casefold()
    known = {name.casefold(): name for name in other_given_names(person)}
    if wanted not in known:
        return ""
    alternates = person.get_alternate_names()
    alternate_firsts = [split_given_names(n.get_first_name())[0] for n in alternates]
    call_names = [
        str(n.get_call_name() or "") for n in [person.get_primary_name()] + alternates
    ]
    if wanted in {first[0].casefold() for first in alternate_firsts if first}:
        kind = _("alternate name")
    elif wanted in {name.strip().casefold() for name in call_names}:
        kind = _("call name")
    else:
        kind = _("nickname")
    return _('"%(name)s" (%(kind)s)') % {"name": known[wanted], "kind": kind}


def pair_relatives(
    source_items: list[Any], target_items: list[Any], resolve: Any
) -> list[tuple[Any, Any]]:
    """
    Pair incoming relatives with the tree person's relatives of one role.

    ``resolve`` maps the handle of an incoming person to the handle of the
    person in the tree that it stands for (None when there is none). A
    relative the tree person already has is paired with it whatever the
    order of the two lists. Returns (incoming, tree) pairs: the pairs first,
    in incoming order, then incoming relatives the tree person lacks, then
    relatives only the tree person has. The missing side of an unpaired
    relative is None.
    """
    unused = list(target_items)
    paired: list[tuple[Any, Any]] = []
    source_only: list[tuple[Any, Any]] = []
    for s_rel in source_items:
        wanted = resolve(s_rel.handle) if unused else None
        for position, t_rel in enumerate(unused):
            if wanted and t_rel.handle == wanted:
                del unused[position]
                paired.append((s_rel, t_rel))
                break
        else:
            source_only.append((s_rel, None))
    return paired + source_only + [(None, t_rel) for t_rel in unused]


def person_events_by_type(db: Any, person: Person) -> dict[str, list[EventHandle]]:
    """
    Return visible event handles grouped by event type, preserving order.

    Internal ``_PPEXCLUDE``/``_FSLINK`` markers and empty events (no date,
    place or description) are left out, matching the compare window.
    """
    groups: dict[str, list[EventHandle]] = {}
    for event_ref in person.get_event_ref_list():
        try:
            event = safe_get_event(db, event_ref.ref)
            if not event:
                continue
            event_type = str(event.get_type())
            if event_type in ("_PPEXCLUDE", "_FSLINK"):
                continue
            if is_empty_event(event, db):
                continue
            groups.setdefault(event_type, []).append(event.handle)
        except Exception:
            continue
    return groups


# -------------------------------------------------------------------------
#
# GWizardAddNewDialog
#
# -------------------------------------------------------------------------
class GWizardAddNewDialog(Gtk.Dialog):
    """
    Confirm adding an incoming person as new, and choose whether to link
    their families to people who are already in the tree.
    """

    def __init__(
        self,
        gwizard: GedGWizard,
        source_handle: PersonHandle,
        parent: Gtk.Window | None = None,
    ) -> None:
        """
        :param gwizard: A GedGWizard whose connect/load steps already ran.
        :param source_handle: Handle of the incoming person to add.
        """
        Gtk.Dialog.__init__(self, transient_for=parent, modal=True)
        self.set_title(_("Add as New Person"))
        self.set_default_size(460, 380)
        self.set_border_width(6)

        source_db = gwizard.context.get("source_db")
        person = safe_get_person(source_db, source_handle) if source_db else None
        if person is None:
            raise HandleError(_("Source person no longer exists: %s") % source_handle)
        entries = gwizard.link_preview(source_handle)

        box = self.get_content_area()
        box.set_spacing(8)
        heading = Gtk.Label(xalign=0.0)
        heading.set_markup(
            "<b>%s</b>" % GLib.markup_escape_text(name_displayer.display(person))
        )
        box.pack_start(heading, False, False, 0)

        self._link_check = Gtk.CheckButton(label=_("Link family relationships"))
        self._link_check.set_active(True)
        self._link_check.set_sensitive(bool(entries))
        box.pack_start(self._link_check, False, False, 0)

        # Parents, spouses and children with nobody in the tree.
        missing = missing_relative_names(gwizard, source_handle)
        self._relatives_check = Gtk.CheckButton(
            label=_("Also add relatives who are not in your tree as new people")
        )
        self._relatives_check.set_active(False)
        self._relatives_check.set_sensitive(bool(missing))
        if missing:
            self._relatives_check.set_tooltip_text(", ".join(missing))
        self._relatives_check.set_margin_start(18)
        box.pack_start(self._relatives_check, False, False, 0)
        self._link_check.connect(
            "toggled",
            lambda check: self._relatives_check.set_sensitive(
                check.get_active() and bool(missing)
            ),
        )

        if entries:
            intro = _(
                "Relatives who are already in your tree are linked to the new "
                "person. The others are linked when they are added."
            )
            preview = Gtk.Label(
                label=format_link_preview(entries), xalign=0.0, selectable=True
            )
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroll.set_shadow_type(Gtk.ShadowType.IN)
            scroll.add(preview)
        else:
            intro = _("This person has no families in the incoming file.")
            scroll = None
        note = Gtk.Label(label=intro, xalign=0.0)
        note.set_line_wrap(True)
        box.pack_start(note, False, False, 0)
        if scroll is not None:
            box.pack_start(scroll, True, True, 0)
        # Pictures whose files are missing, or a tree without a base path.
        pictures = media_note(
            media_handles_of(person, source_db), source_db, gwizard.db
        )
        if pictures:
            media_label = Gtk.Label(label=pictures, xalign=0.0)
            media_label.set_line_wrap(True)
            box.pack_start(media_label, False, False, 0)

        self.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.add_button(_("_Add"), Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.show_all()

    @property
    def link_families(self) -> bool:
        """Return True when the families should be linked."""
        return bool(self._link_check.get_active())

    @property
    def add_missing_relatives(self) -> bool:
        """Return True when relatives the tree lacks should be added too."""
        return self.link_families and bool(
            self._relatives_check.get_active() and self._relatives_check.get_sensitive()
        )


# ------------------------------------------------------------
#
# GWizardMergeDialog
#
# ------------------------------------------------------------
class GWizardMergeDialog(Gtk.Dialog):
    """
    Modal dialog to review one source/target person pair and move
    fields between the two trees before committing to the database.
    """

    def __init__(
        self,
        dbstate: Any,
        gwizard: GedGWizard,
        source_handle: PersonHandle,
        target_handle: PersonHandle | None,
        parent: Gtk.Window | None = None,
        hidden_sections: Iterable[str] = (),
        incoming_title: str | None = None,
    ) -> None:
        """
        Build the modal merge dialog for one source/target person pair.

        :param dbstate: Active Gramps DB state manager (target tree).
        :param gwizard: A GedGWizard whose connect/load steps already ran.
        :param source_handle: Handle of the person in the GEDCOM (source) DB.
        :param target_handle: Handle of the person in the target DB, or None
            to add the source person as a new one.
        :param hidden_sections: Sections to leave out, by key (see
            MERGE_SECTIONS), for callers whose incoming person has no
            family, such as a record attached to an existing person.
        :param incoming_title: Heading for the incoming (left) column;
            defaults to "Incoming GEDCOM: <file name>".
        """
        Gtk.Dialog.__init__(self, transient_for=parent, modal=True)
        self.set_title(_("GWizard Merge"))
        self.set_default_size(1290, 850)
        self.set_border_width(6)
        ensure_diff_styles_installed()

        self.gwizard = gwizard
        source_db = gwizard.context.get("source_db")
        if source_db is None:
            raise HandleError(_("No source database available for merge"))
        self.source_db = source_db
        self.target_db = dbstate.db
        self.source_handle = source_handle
        self.target_handle = target_handle
        source_person = safe_get_person(self.source_db, source_handle)
        if source_person is None:
            # The caller may hold a handle that no longer resolves (the
            # comparison window keeps pairing data across merges).
            raise HandleError(_("Source person no longer exists: %s") % source_handle)
        self.source_person: Person = source_person
        self.target_person: Person | None = safe_get_person(
            self.target_db, target_handle
        )
        if target_handle and self.target_person is None:
            raise HandleError(_("Target person no longer exists: %s") % target_handle)

        self._hidden_sections = frozenset(hidden_sections)
        self._incoming_title = incoming_title
        self._resolutions: dict[str, str] = {}
        self._mergeable_count: int = 0
        # Relative rows (by resolution key) whose relative has nobody in
        # the tree, with the text shown for them.
        self._missing_relatives: dict[str, str] = {}
        self._matched_sources: set[str] = set()

        box = self.get_content_area()
        self._people_row = self._build_people_row()
        box.pack_start(self._people_row, False, False, 0)
        self._fields_table = self._build_fields_table()
        box.pack_start(self._fields_table, True, True, 0)
        self._relatives_check: Gtk.CheckButton | None = None
        if self._missing_relatives:
            self._relatives_check = Gtk.CheckButton(
                label=_("Add chosen relatives who are not in your tree as new people")
            )
            self._relatives_check.set_active(True)
            self._relatives_check.set_tooltip_text(
                _(
                    "A relative row you move across links that relative to "
                    "the matching person in your tree. These have nobody in "
                    "your tree, so with this off they are left out."
                )
            )
            box.pack_start(self._relatives_check, False, False, 0)
            names = Gtk.Label(
                label=_("Not in your tree: %s")
                % "; ".join(self._missing_relatives.values()),
                xalign=0.0,
            )
            names.set_line_wrap(True)
            names.set_margin_start(24)
            box.pack_start(names, False, False, 0)

        bar = self.get_action_area()
        btn_cancel = Gtk.Button(label=_("Cancel"))
        btn_cancel.connect("clicked", self.cb_cancel)
        bar.pack_start(btn_cancel, False, False, 0)
        self._btn_apply = Gtk.Button(label=_("Apply"))
        self._btn_apply.get_style_context().add_class("suggested-action")
        self._btn_apply.connect("clicked", self.cb_apply)
        self._btn_apply.set_sensitive(self._mergeable_count > 0)
        bar.pack_start(self._btn_apply, False, False, 0)

        self.show_all()

    # ------------------------------------------------------------------
    # Styling helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _format_diff_line(
        label: str,
        left_val: str,
        right_val: str,
        show_label: bool,
        is_left: bool,
    ) -> str:
        """
        Format a line with Pango markup for the merge dialog.

        The entire line is rendered in italic. Words that differ between
        the left and right values are rendered in bold.

        :param label: The field label (e.g., "Given Name").
        :param left_val: The value for this side.
        :param right_val: The value for the other side (for comparison).
        :param show_label: Whether to include the label in the display.
        :param is_left: True if this is the left cell, False for right.
        :returns: Pango markup string.
        """
        # If values are the same, just return plain text (no highlighting)
        if left_val == right_val:
            if show_label:
                plain_text = glocale.translation.gettext("%(label)s: %(value)s") % {
                    "label": label,
                    "value": left_val,
                }
            else:
                plain_text = left_val
            return GLib.markup_escape_text(plain_text)

        # Split into words for word-level comparison
        left_words = left_val.split()
        right_words = right_val.split()

        def _strip_trailing_punct(word: str) -> tuple[str, str]:
            """Split an unescaped word into (word_part, trailing_punct).

            :returns: Tuple of (cleaned_word, trailing_punctuation).
            """
            idx = len(word)
            while idx > 0 and word[idx - 1] in ",.;:!?)}":
                idx -= 1
            return word[:idx], word[idx:]

        # Word-by-word comparison
        parts: list[str] = []
        for i, word in enumerate(left_words):
            # Strip punctuation from the UNESCAPED word
            left_content, left_punct = _strip_trailing_punct(word)

            if i < len(right_words):
                other_word = right_words[i]
                right_content, _ = _strip_trailing_punct(other_word)
                # Compare unescaped content
                if left_content == right_content:
                    # Word matches (ignoring trailing punctuation) - just italic
                    parts.append("<i>%s</i>" % GLib.markup_escape_text(word))
                else:
                    # Word differs - bold only the word content, keep punct in italic
                    parts.append(
                        "<i><b>%s</b></i>%s"
                        % (
                            GLib.markup_escape_text(left_content),
                            GLib.markup_escape_text(left_punct),
                        )
                    )
            else:
                # Extra word in left_val - bold the content, keep punct in italic
                parts.append(
                    "<i><b>%s</b></i>%s"
                    % (
                        GLib.markup_escape_text(left_content),
                        GLib.markup_escape_text(left_punct),
                    )
                )

        value_markup = " ".join(parts)

        if show_label:
            # Add the label in italic before the value
            label_esc = GLib.markup_escape_text(
                glocale.translation.gettext("%s:") % label
            )
            # Remove inner <i> tags since they're redundant when wrapped in outer <i>
            value_no_i = value_markup.replace("<i>", "").replace("</i>", "")
            return "<i>%s %s</i>" % (label_esc, value_no_i)
        else:
            return value_markup

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_people_row(self) -> Gtk.Widget:
        """
        Build the top bar with the two person names and a single
        right-pointing arrow (data always flows GEDCOM -> Gramps, so the
        source is on the left and the destination on the right).
        """
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        left = Gtk.Label(label=name_displayer.display(self.source_person))
        left.set_xalign(0.0)
        dash = Gtk.Label(label=_("\u2192"))
        dash.set_xalign(0.5)
        right = Gtk.Label(
            label=(
                name_displayer.display(self.target_person)
                if self.target_person is not None
                else _("New person")
            )
        )
        right.set_xalign(0.0)
        row.pack_start(left, True, True, 0)
        row.pack_start(dash, False, False, 0)
        row.pack_start(right, True, True, 0)
        return row

    def _build_fields_table(self) -> Gtk.Widget:
        """
        Build the scrollable grid of field rows with arrow buttons.
        """
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        self._grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        self._value_column_size_group = Gtk.SizeGroup(Gtk.SizeGroupMode.HORIZONTAL)
        scrolled.add(self._grid)
        self._row_index = 0
        self._populate_fields()
        return scrolled

    def _populate_fields(self) -> None:
        """
        Fill the grid with the four sections used by the GWizardCompare
        details panel (Individual Details, Family Relations, Children,
        Events & Other Records), each row showing the source value on the
        left and the target (destination) value on the right with an
        arrow between.
        """
        left = self.source_person
        # The dialog also opens in "add as new" mode, where there is no
        # target person yet; the right column then shows placeholders.
        right = self.target_person if self.target_person is not None else Person()
        td = self.target_db
        sd = self.source_db
        grid = self._grid

        def header(text: str, xalign: float = 0.0) -> Gtk.Label:
            """Return a bold column-heading label."""
            lab = Gtk.Label()
            lab.set_xalign(xalign)
            lab.set_halign(Gtk.Align.FILL)
            lab.set_hexpand(True)
            lab.set_markup("<b>%s</b>" % GLib.markup_escape_text(text))
            return lab

        # Callers set these in __init__; tests that build the dialog by hand
        # may not, so fall back to showing everything.
        hidden_sections: frozenset[str] = getattr(self, "_hidden_sections", frozenset())
        hiding = [False]
        incoming_title = getattr(self, "_incoming_title", None)
        source_path = self.gwizard.context.get("gedcom_path")
        if not incoming_title and source_path:
            filename = truncate_display_name(
                os.path.basename(source_path),
                max_length=30,
                preserve_extension=True,
            )
            incoming_title = _("Incoming GEDCOM: %s") % filename
        if not incoming_title:
            incoming_title = _("Incoming GEDCOM")
        tree_name = self.target_db.get_dbname()
        if tree_name:
            tree_name = truncate_display_name(tree_name, max_length=30)
            current_title = _("Current Family Tree: %s") % tree_name
        else:
            current_title = _("Current Family Tree")

        left_header = header(incoming_title)
        right_header = header(current_title)
        self._value_column_size_group.add_widget(left_header)
        self._value_column_size_group.add_widget(right_header)
        grid.attach(left_header, 0, 0, 1, 1)
        grid.attach(Gtk.Label(label=""), 1, 0, 1, 1)
        grid.attach(right_header, 2, 0, 1, 1)
        self._row_index = 1

        def section(title: str, key: str) -> None:
            """
            Add a bold section heading and a separator beneath it, or, for
            a hidden section, leave out the heading and the rows after it.
            """
            hiding[0] = key in hidden_sections
            if hiding[0]:
                return
            grid.attach(header(title, xalign=0.5), 0, self._row_index, 3, 1)
            self._row_index += 1
            grid.attach(
                Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL),
                0,
                self._row_index,
                3,
                1,
            )
            self._row_index += 1

        def add_row(
            key: str | None,
            label: str,
            left_val: Any,
            right_val: Any,
            is_nullable_identity: bool = False,
            show_label: bool = True,
            left_obj: Any = None,
            right_obj: Any = None,
            in_tree_as: Any = None,
            right_note: str = "",
        ) -> None:
            """
            Add a row comparing one field of the two people.

            ``in_tree_as`` is the tree event that already holds all of the
            incoming one: the row then says so and gets no arrow.
            ``right_note`` is a remark shown under the tree's value.
            """
            if hiding[0]:
                return
            ls = "" if left_val is None else str(left_val)
            rs = "" if right_val is None else str(right_val)
            same = not field_values_differ(ls, rs)
            if is_nullable_identity:
                same = bool(ls) == bool(rs)

            # Build Pango markup with italic for entire line and bold for diffs
            left_text = self._format_diff_line(label, ls, rs, show_label, is_left=True)
            right_text = self._format_diff_line(
                label, rs, ls, show_label, is_left=False
            )
            left_sources = sources_line(sd, left_obj)
            right_sources = sources_line(td, right_obj)
            if left_sources:
                left_text += "\n<small><i>%s</i></small>" % GLib.markup_escape_text(
                    left_sources
                )
            if right_sources:
                right_text += "\n<small><i>%s</i></small>" % GLib.markup_escape_text(
                    right_sources
                )

            if in_tree_as is not None:
                key = None
                note = "" if same else _("◀ already in tree")
                tree_type = str(in_tree_as.get_type())
                if left_obj is not None and str(left_obj.get_type()) != tree_type:
                    # Held as another kind of event, such as "Alt. Birth".
                    note = _("◀ already in tree as %s") % tree_type
                if note:
                    right_text += "\n<small><b>%s</b></small>" % (
                        GLib.markup_escape_text(note)
                    )

            if right_note:
                right_text += "\n<small><b>%s</b></small>" % (
                    GLib.markup_escape_text(right_note)
                )

            supports_alt = (
                key in ("birth_event", "death_event")
                and left_obj is not None
                and right_obj is not None
            )
            if supports_alt:
                try:
                    date_cmp = compare_date_specificity(
                        left_obj.get_date_object(), right_obj.get_date_object()
                    )
                except Exception:
                    date_cmp = 0
                try:
                    s_pl = safe_get_place(sd, left_obj.get_place_handle())
                    t_pl = safe_get_place(td, right_obj.get_place_handle())
                    place_cmp = compare_place_specificity(s_pl, t_pl, sd, td)
                except Exception:
                    place_cmp = 0

                if date_cmp < 0 or place_cmp < 0:
                    right_text += (
                        "\n<small><b>%s</b></small>"
                        % GLib.markup_escape_text(_("◀ tree has more detail"))
                    )
                elif date_cmp > 0 or place_cmp > 0:
                    left_text += "\n<small><b>%s</b></small>" % GLib.markup_escape_text(
                        _("incoming has more detail ▶")
                    )

            left_cell = create_diff_cell(left_text, not same, 0.0)
            right_cell = create_diff_cell(right_text, not same, 0.0)
            self._value_column_size_group.add_widget(left_cell)
            self._value_column_size_group.add_widget(right_cell)
            btn = None
            if key is not None:

                def _create_btn() -> Gtk.Button:
                    """Return the arrow button for a relative row."""
                    if supports_alt:
                        try:
                            return self._make_arrow(
                                key, label or _("Child"), supports_alternate=True
                            )
                        except TypeError:
                            return self._make_arrow(key, label or _("Child"))
                    return self._make_arrow(key, label or _("Child"))

                if is_nullable_identity:
                    if ls and not rs:
                        btn = _create_btn()
                        self._mergeable_count += 1
                elif not same and ls:
                    btn = _create_btn()
                    self._mergeable_count += 1
            gap = btn if btn is not None else Gtk.Label(label="")
            grid.attach(left_cell, 0, self._row_index, 1, 1)
            grid.attach(gap, 1, self._row_index, 1, 1)
            grid.attach(right_cell, 2, self._row_index, 1, 1)
            self._row_index += 1

        def rel_items(db: Any, person: Person, role: str) -> list[Person]:
            """Return a person's relatives in one role, sorted."""
            if role == "spouse":
                items = self._spouses(db, person)
            elif role == "child":
                items = self._children(db, person)
            else:
                items = self._parents(db, person, role)
            # By name, then birth year, as in the compare window, so rows
            # that do not pair up still line up in the same order.
            return self._sorted_relatives(db, items)

        def rel_sources(
            db: Any, person: Person | None, other: Person | None, role: str
        ) -> list[Any] | None:
            """
            Return the objects whose citations source a relationship:
            the family and the person's child reference for a parent, the
            family and its marriage events for a spouse, the child
            reference for a child. ``None`` when there is no related person.
            """
            if person is None or other is None:
                return None
            objs: list[Any] = []
            try:
                if role in ("father", "mother"):
                    for fh in person.get_parent_family_handle_list():
                        fam = safe_get_family(db, fh)
                        if fam and other.handle in (
                            fam.get_father_handle(),
                            fam.get_mother_handle(),
                        ):
                            objs.append(fam)
                            objs.extend(
                                r
                                for r in fam.get_child_ref_list()
                                if r.ref == person.handle
                            )
                elif role == "spouse":
                    for fh in person.get_family_handle_list():
                        fam = safe_get_family(db, fh)
                        if fam and other.handle in (
                            fam.get_father_handle(),
                            fam.get_mother_handle(),
                        ):
                            objs.append(fam)
                            for ev_ref in fam.get_event_ref_list():
                                ev = safe_get_event(db, ev_ref.ref)
                                if ev and ev.get_type() == EventType.MARRIAGE:
                                    objs.append(ev)
                else:
                    for fh in person.get_family_handle_list():
                        fam = safe_get_family(db, fh)
                        if fam:
                            objs.extend(
                                r
                                for r in fam.get_child_ref_list()
                                if r.ref == other.handle
                            )
            except Exception:
                LOG.debug("Could not gather relationship citations", exc_info=True)
            return objs

        genders = {
            Person.MALE: _("Male"),
            Person.FEMALE: _("Female"),
            Person.OTHER: _("Other"),
            Person.UNKNOWN: _("Unknown"),
        }

        # ---------- Individual Details ----------
        section(_("Individual Details"), "individual")
        left_name = left.get_primary_name()
        right_name = right.get_primary_name()
        # "Peggy" for the tree's Margaret is no conflict when the tree lists it.
        also_known = known_first_name(left_name.first_name, right)
        add_row(
            "given_name",
            _("Given Name"),
            left_name.first_name,
            right_name.first_name,
            right_note=(_("◀ also in tree as %s") % also_known if also_known else ""),
        )
        left_surname = surname_text(left_name)
        right_surname = surname_text(right_name)
        add_row(
            "surname",
            _("Surname"),
            left_surname,
            right_surname,
        )
        left_prefix = surname_prefix_text(left_name)
        right_prefix = surname_prefix_text(right_name)
        add_row(
            "surname_prefix",
            _("Surname Prefix"),
            left_prefix,
            right_prefix,
        )
        for key, label, getter in (
            ("nickname", _("Nickname"), "get_nick_name"),
            ("call_name", _("Call Name"), "get_call_name"),
            ("suffix", _("Suffix"), "get_suffix"),
            ("title", _("Title"), "get_title"),
        ):
            left_value = getattr(left_name, getter)()
            right_value = getattr(right_name, getter)()
            if left_value or right_value:
                add_row(key, label, left_value, right_value)
        add_row(
            "name_sources" if left_name.get_citation_list() else None,
            _("Name Sources"),
            sources_value(sd, left_name),
            sources_value(td, right_name),
        )
        add_row(
            "gender",
            _("Gender"),
            genders.get(left.get_gender(), _("Unknown")),
            genders.get(right.get_gender(), _("Unknown")),
        )

        def known_event(s_event: Any, t_event: Any) -> Any:
            """Return the tree event if the incoming one adds nothing to it."""
            if s_event is None or t_event is None:
                return None
            return t_event if adds_nothing(td, t_event, sd, s_event) else None

        def known_vital(s_event: Any, t_event: Any) -> Any:
            """
            Return the tree's birth or death that already holds all of the
            incoming one: the primary one, else an alternate.
            """
            known = known_event(s_event, t_event)
            if known is not None or s_event is None:
                return known
            for ref in right.get_event_ref_list():
                other = safe_get_event(td, ref.ref)
                if other is not None and event_kind(other) == event_kind(s_event):
                    known = known or known_event(s_event, other)
            return known

        l_b = self._event_for(sd, left, "birth")
        r_b = self._event_for(td, right, "birth")
        s_birth = safe_get_event(sd, l_b[2]) if l_b[2] else None
        t_birth = safe_get_event(td, r_b[2]) if r_b[2] else None
        add_row(
            "birth_event",
            _("Birth"),
            self._event_display_from(l_b),
            self._event_display_from(r_b),
            left_obj=s_birth,
            right_obj=t_birth,
            in_tree_as=known_vital(s_birth, t_birth),
        )
        l_d = self._event_for(sd, left, "death")
        r_d = self._event_for(td, right, "death")
        s_death = safe_get_event(sd, l_d[2]) if l_d[2] else None
        t_death = safe_get_event(td, r_d[2]) if r_d[2] else None
        add_row(
            "death_event",
            _("Death"),
            self._event_display_from(l_d),
            self._event_display_from(r_d),
            left_obj=s_death,
            right_obj=t_death,
            in_tree_as=known_vital(s_death, t_death),
        )
        add_row(
            "fsid",
            _("FamilySearch ID"),
            get_fsftid(left),
            get_fsftid(right),
            is_nullable_identity=True,
        )

        add_row(
            "person_sources" if left.get_citation_list() else None,
            _("Person Sources"),
            sources_value(sd, left),
            sources_value(td, right),
        )

        def note_missing_relative(key: str, s_rel: Person, text: str) -> None:
            """Remember a relative row whose relative the tree lacks."""
            if self.gwizard.target_person_for(s_rel.handle) is not None:
                return
            # A name match refused only for its birth year is not added.
            if s_rel.handle in (self.gwizard.context.get("refused_matches") or {}):
                return
            if not hasattr(self, "_missing_relatives"):
                self._missing_relatives = {}
            self._missing_relatives[key] = text

        # ---------- Family Relations ----------
        section(_("Family Relations"), "family_relations")
        for role, title in (
            ("father", _("Father")),
            ("mother", _("Mother")),
            ("spouse", _("Spouse")),
        ):
            t_items = rel_items(td, right, role)
            s_items = rel_items(sd, left, role)
            for s_rel, t_rel in pair_relatives(
                s_items, t_items, self.gwizard.target_person_for
            ):
                t_text = self._related_text(t_rel, td) if t_rel else ""
                s_text = self._related_text(s_rel, sd) if s_rel else ""
                # A relative the tree person already has needs no arrow.
                relative_key = (
                    role + ":" + s_rel.handle if s_rel and not t_rel else None
                )
                if relative_key and not hiding[0]:
                    note_missing_relative(relative_key, s_rel, s_text)
                add_row(
                    relative_key,
                    title,
                    s_text,
                    t_text,
                    left_obj=rel_sources(sd, left, s_rel, role),
                    right_obj=rel_sources(td, right, t_rel, role),
                )

        # ---------- Children ----------
        section(_("Children"), "children")
        t_items = rel_items(td, right, "child")
        s_items = rel_items(sd, left, "child")
        for s_rel, t_rel in pair_relatives(
            s_items, t_items, self.gwizard.target_person_for
        ):
            t_text = self._related_text(t_rel, td) if t_rel else ""
            s_text = self._related_text(s_rel, sd) if s_rel else ""
            child_key = "child:" + s_rel.handle if s_rel and not t_rel else None
            if child_key and not hiding[0]:
                note_missing_relative(child_key, s_rel, s_text)
            add_row(
                child_key,
                "",
                s_text,
                t_text,
                show_label=False,
                left_obj=rel_sources(sd, left, s_rel, "child"),
                right_obj=rel_sources(td, right, t_rel, "child"),
            )

        # ---------- Events & Other Records ----------
        section(_("Events & Other Records"), "events")
        primary_source_fields = {
            handle: field
            for handle, field in (
                (l_b[2], "birth_event"),
                (l_d[2], "death_event"),
            )
            if handle
        }
        source_groups = person_events_by_type(sd, left)
        target_groups = person_events_by_type(td, right)

        # Pair on event data, not rendered text: the same event can be written
        # differently on the two sides. The apply step pairs the same way.
        for s_handle, t_handle in pair_events(
            sd,
            [handle for group in source_groups.values() for handle in group],
            td,
            [handle for group in target_groups.values() for handle in group],
        ):
            s_event = safe_get_event(sd, s_handle) if s_handle else None
            t_event = safe_get_event(td, t_handle) if t_handle else None
            shown = s_event or t_event
            if shown is None:
                continue
            source_event_key: str | None = (
                primary_source_fields.get(s_handle, "event:" + s_handle)
                if s_handle
                else None
            )
            add_row(
                source_event_key,
                str(shown.get_type()),
                self._event_line_from(sd, s_event) if s_event else "",
                self._event_line_from(td, t_event) if t_event else "",
                left_obj=s_event,
                right_obj=t_event,
                in_tree_as=known_event(s_event, t_event),
            )

        # ---------- Other Details ----------
        # Alternate names, attributes, addresses and notes are added to the
        # person, never replaced, so each incoming item the tree person
        # lacks gets an arrow that copies it over.
        other_rows = [
            (kind, row)
            for kind in EXTRA_KINDS
            for row in pair_extra_items(kind, left, sd, right, td)
        ]
        if other_rows:
            section(_("Other Details"), "other")
        for kind, (s_index, s_item, _t_index, t_item) in other_rows:
            add_row(
                (
                    "%s:%d" % (kind, s_index)
                    if s_item is not None and t_item is None and s_index is not None
                    else None
                ),
                extra_label(kind),
                extra_text(kind, s_item, sd, td) if s_item is not None else "",
                extra_text(kind, t_item, td) if t_item is not None else "",
                # Notes, links and media carry no citations of their own to show.
                left_obj=s_item if kind not in ("note", "url", "media") else None,
                right_obj=t_item if kind not in ("note", "url", "media") else None,
            )

        # ---------- Families ----------
        # The families the incoming person heads, set against the tree's
        # counterparts. An arrow merges one family: it adds a family the
        # tree lacks, fills in missing events and members, and takes the
        # incoming relationship type.
        family_entries = (
            self.gwizard.family_compare(left.handle, right.handle)
            if right.handle
            else []
        )
        if family_entries:
            section(_("Families"), "families")
        for entry in family_entries:
            add_row(
                (
                    "family:%s" % entry["sf_handle"]
                    if entry["differences"] and entry["actionable"]
                    else None
                ),
                _("Family"),
                entry["source_text"],
                entry["target_text"],
            )

    # ------------------------------------------------------------------
    # Data helpers
    # ------------------------------------------------------------------
    def _event_year(self, db: Any, person: Person, kind: str) -> str:
        """
        Return the year of the person's birth/death event, or ''.
        ``kind`` is 'birth' or 'death'.
        """
        try:
            _date, _place, handle = self._event_for(db, person, kind)
            if not handle:
                return ""
            event = safe_get_event(db, handle)
            if event:
                return str(event.get_date_object().get_year() or "")
        except Exception:
            pass
        return ""

    def _event_for(
        self, db: Any, person: Person, kind: str
    ) -> tuple[str, str | None, EventHandle | None]:
        """
        Return (date_display, place_name, event_handle) for the person's
        birth/death event, or ('', None, None). ``kind`` is 'birth' or
        'death'.
        """
        if kind == "birth":
            ref = vital_event_ref(db, person, "birth")
        else:
            ref = vital_event_ref(db, person, "death")
        if not ref:
            return "", None, None
        try:
            event = safe_get_event(db, ref.ref)
            if not event:
                return "", None, None
            # Same place name and spacing as the Events & Other Records
            # lines, so one event reads the same in both places.
            date_str = " ".join(
                glocale.date_displayer.display(event.get_date_object()).split()
            )
            place = ""
            ph = event.get_place_handle()
            if ph:
                place_obj = safe_get_place(db, ph)
                if place_obj:
                    place = " ".join((place_obj.get_name().get_value() or "").split())
            return date_str, place or None, event.handle
        except Exception:
            return "", None, None

    def _event_display_from(self, event: tuple[str, str | None, str | None]) -> str:
        """Format a birth/death event tuple for display."""
        date_str, place, _handle = event
        return ", ".join(p for p in (date_str, place or "") if p)

    def _event_line_from(self, db: Any, event: Any) -> str:
        """
        Return an event's date, place, and description for display.

        Each part has its whitespace collapsed (leading, trailing and
        embedded runs), matching the compare window's event lines.
        """
        if not event:
            return ""
        date_str = " ".join(
            glocale.date_displayer.display(event.get_date_object()).split()
        )
        place = ""
        ph = event.get_place_handle()
        if ph:
            try:
                place_obj = safe_get_place(db, ph)
                if place_obj:
                    place = " ".join((place_obj.get_name().get_value() or "").split())
            except Exception:
                pass
        details = ", ".join(p for p in (date_str, place) if p)
        description = " ".join((event.get_description() or "").split())
        if description:
            details += f" ({description})" if details else description
        return details

    def _vitals_text(self, person: Person, db: Any) -> str:
        """
        Return the compact vital summary for a person in the form
        ``b.<year> (<birth place>) d.<year>``, or ''.
        """
        birth_year = self._event_year(db, person, "birth")
        death_year = self._event_year(db, person, "death")
        birth_place: str | None = ""
        try:
            _d, birth_place, _h = self._event_for(db, person, "birth")
        except Exception:
            pass
        birth_part = ""
        if birth_year:
            birth_part = "b. %s" % birth_year
            if birth_place:
                birth_part += " (%s)" % birth_place
        parts = [
            p for p in (birth_part, "d. %s" % death_year if death_year else "") if p
        ]
        return " ".join(parts)

    def _related_text(self, person: Person, db: Any) -> str:
        """
        Return ``<display name> (b.<year> ... d.<year>)`` for a related
        person, omitting the parenthetical when no vitals are known.
        """
        name = name_displayer.display(person)
        vitals = self._vitals_text(person, db)
        return "%s (%s)" % (name, vitals) if vitals else name

    def _sorted_relatives(self, db: Any, persons: list[Person]) -> list[Person]:
        """
        Return relatives sorted by display name, then birth year (undated
        last), whatever order the tree stores them in.
        """

        def sort_key(related: Person) -> tuple[str, bool, str]:
            """Return the (name, no year, year) sort key of a relative."""
            try:
                name = name_displayer.display(related).casefold()
            except Exception:
                name = ""
            year = self._event_year(db, related, "birth")
            return (name, not year, year.zfill(4))

        return sorted(persons, key=sort_key)

    def _parents(self, db: Any, person: Person, role: str) -> list[Person]:
        """Return the person's fathers or mothers, depending on role."""
        out = []
        seen = set()
        for fh in person.get_parent_family_handle_list():
            fam = safe_get_family(db, fh)
            if not fam:
                continue
            handle = (
                fam.get_father_handle() if role == "father" else fam.get_mother_handle()
            )
            if handle and handle not in seen:
                seen.add(handle)
                person_obj = safe_get_person(db, handle)
                if person_obj:
                    out.append(person_obj)
        return out

    def _spouses(self, db: Any, person: Person) -> list[Person]:
        """Return the person's spouses."""
        out = []
        seen = set()
        for fh in person.get_family_handle_list():
            fam = safe_get_family(db, fh)
            if not fam:
                continue
            fh_ = fam.get_father_handle()
            mh = fam.get_mother_handle()
            handle = mh if fh_ == person.handle else fh_
            if handle and handle not in seen:
                seen.add(handle)
                person_obj = safe_get_person(db, handle)
                if person_obj:
                    out.append(person_obj)
        return out

    def _children(self, db: Any, person: Person) -> list[Person]:
        """Return the person's children."""
        out = []
        seen = set()
        for fh in person.get_family_handle_list():
            fam = safe_get_family(db, fh)
            if not fam:
                continue
            for child_ref in fam.get_child_ref_list():
                handle = child_ref.ref
                if handle in seen:
                    continue
                seen.add(handle)
                child = safe_get_person(db, handle)
                if child:
                    out.append(child)
        return out

    # ------------------------------------------------------------------
    # Data-loss checks (warning before a merge overwrites better data)
    # ------------------------------------------------------------------

    def _check_data_loss(self) -> list[str]:
        """
        Return a line for each chosen value that replaces a different one
        in the tree without keeping it.

        Everything else a merge does keeps what the tree holds: an empty
        incoming value never clears a field, a replaced given name or
        surname is kept as an alternate name, the more detailed date and
        place of a birth or death stay, and other events are added.
        """
        if self.target_person is None:
            return []
        incoming = self.source_person.get_primary_name()
        current = self.target_person.get_primary_name()
        warnings: list[str] = []
        for key, label, getter in (
            ("nickname", _("Nickname"), "get_nick_name"),
            ("call_name", _("Call Name"), "get_call_name"),
            ("suffix", _("Suffix"), "get_suffix"),
            ("title", _("Title"), "get_title"),
        ):
            if self._resolutions.get(key) != "source":
                continue
            s_val = (getattr(incoming, getter)() or "").strip()
            t_val = (getattr(current, getter)() or "").strip()
            if s_val and t_val and s_val != t_val:
                warnings.append(
                    _("%(field)s '%(old)s' would be replaced by '%(new)s'.")
                    % {"field": label, "old": t_val, "new": s_val}
                )
        return warnings

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------
    def _make_arrow(
        self, key: str, label: str, supports_alternate: bool = False
    ) -> Gtk.Button:
        """
        Build an action button that transfers or merges the source value
        into the current family tree when clicked.
        """
        # A birth or death is listed twice (Individual Details and Events),
        # so every button of a field shows and changes the same choice.
        if not hasattr(self, "_key_buttons"):
            self._key_buttons: dict[str, list[Gtk.Button]] = {}
            self._alternate_keys: set[str] = set()
        if supports_alternate:
            self._alternate_keys.add(key)
        supports_alternate = key in self._alternate_keys
        btn = Gtk.Button(label=_("=>"))
        self._key_buttons.setdefault(key, []).append(btn)
        if supports_alternate:
            btn.set_tooltip_text(
                _(
                    "Click to merge (upgrades lower-detail fields and adds citations);\n"
                    "click again to add as Alternate event (+ALT);\n"
                    "click again to keep tree value."
                )
            )
        else:
            btn.set_tooltip_text(
                _("Move %s to current family tree;\nclick again to keep tree value.")
                % label
            )
        btn.connect("clicked", self.cb_field_clicked, key, supports_alternate)
        return btn

    def cb_field_clicked(
        self, button: Gtk.Button, key: str, supports_alternate: bool = False
    ) -> None:
        """
        Record the user's choice to merge or add the source value.
        """
        current = self._resolutions.get(key)
        if current is None:
            label = _("\u2713")
            self._resolutions[key] = "source"
        elif current == "source" and (
            supports_alternate or key in getattr(self, "_alternate_keys", ())
        ):
            label = _("+ALT")
            self._resolutions[key] = "alternate"
        else:
            # The last click takes the choice back (keep the tree value).
            label = _("=>")
            self._resolutions.pop(key, None)
        for shown in getattr(self, "_key_buttons", {}).get(key) or [button]:
            shown.set_label(label)

    def _find_dangling_references(self) -> dict[str, list[str]]:
        """
        Scan selected resolutions to find referenced objects (Notes, Media,
        Citations, Sources, Repositories) that do not exist in target DB.
        """
        missing: dict[str, set[str]] = {
            "note": set(),
            "media": set(),
            "source": set(),
            "citation": set(),
            "repository": set(),
        }

        # Gather the primary source objects that will be copied/merged
        events_to_scan = []
        people_to_scan = []
        source_matcher = SourceMatcher(self.target_db)
        matched_sources: set[str] = set()
        self._matched_sources = matched_sources
        extra_citations: list[CitationHandle] = []
        # Objects (LDS ordinances, media references) whose own notes and
        # citations are scanned once the helpers below exist.
        scan_later: list[Any] = []

        if not self.target_handle:  # Adding as new person
            people_to_scan.append(self.source_person)
            # Birth / death
            sb_ref = self.source_person.get_birth_ref()
            if sb_ref:
                events_to_scan.append(sb_ref.ref)
            sd_ref = self.source_person.get_death_ref()
            if sd_ref:
                events_to_scan.append(sd_ref.ref)
            extra_citations.extend(
                self.source_person.get_primary_name().get_citation_list()
            )
            for ordinance in self.source_person.get_lds_ord_list():
                scan_later.append(ordinance)
            for mref in self.source_person.get_media_list():
                scan_later.append(mref)
        else:
            # Merging
            # Check birth_event
            # The same events the Birth/Death rows show and the merge copies.
            if self._resolutions.get("birth_event") == "source":
                sb_ref = vital_event_ref(self.source_db, self.source_person, "birth")
                if sb_ref:
                    events_to_scan.append(sb_ref.ref)
            # Check death_event
            if self._resolutions.get("death_event") == "source":
                sd_ref = vital_event_ref(self.source_db, self.source_person, "death")
                if sd_ref:
                    events_to_scan.append(sd_ref.ref)
            # Check other custom events
            for key, val in self._resolutions.items():
                if val == "source" and key.startswith("event:"):
                    s_evt_h = key.split(":", 1)[1]
                    events_to_scan.append(s_evt_h)
            if self._resolutions.get("name_sources") == "source":
                extra_citations.extend(
                    self.source_person.get_primary_name().get_citation_list()
                )
            if self._resolutions.get("person_sources") == "source":
                extra_citations.extend(self.source_person.get_citation_list())

        # Helper to check target DB existence
        def target_has_note(h: NoteHandle) -> bool:
            """Return True when the target tree has the note."""
            try:
                return bool(self.target_db.get_note_from_handle(h))
            except Exception:
                return False

        def target_has_media(h: MediaHandle) -> bool:
            """Return True when the target tree has the media object."""
            try:
                return bool(self.target_db.get_media_from_handle(h))
            except Exception:
                return False

        def target_has_citation(h: CitationHandle) -> bool:
            """Return True when the target tree has the citation."""
            try:
                return bool(self.target_db.get_citation_from_handle(h))
            except Exception:
                return False

        def target_has_source(h: SourceHandle) -> bool:
            """Return True when the target tree has the source."""
            try:
                return bool(safe_get_source(self.target_db, h))
            except Exception:
                return False

        def target_has_repo(h: RepositoryHandle) -> bool:
            """Return True when the target tree has the repository."""
            try:
                return bool(self.target_db.get_repository_from_handle(h))
            except Exception:
                return False

        # Recursively resolve references
        def scan_notes(nh_list: list[NoteHandle]) -> None:
            """Record the notes the target tree lacks."""
            for nh in nh_list:
                if nh and not target_has_note(nh):
                    missing["note"].add(nh)

        def scan_media(mref_list: list[Any]) -> None:
            """Record the media objects the target tree lacks, with their notes."""
            for mref in mref_list:
                mh = mref.get_reference_handle()
                if mh and mh not in missing["media"] and not target_has_media(mh):
                    missing["media"].add(mh)
                    # Scan media notes
                    try:
                        s_med = self.source_db.get_media_from_handle(mh)
                        if s_med:
                            scan_notes(s_med.get_note_list())
                            for ch in s_med.get_citation_list():
                                scan_citation(ch)
                    except Exception:
                        pass

        def scan_repository(rh: RepositoryHandle | None) -> None:
            """Record a repository the target tree lacks, with its notes."""
            if rh and not target_has_repo(rh):
                missing["repository"].add(rh)
                # Scan repo notes
                try:
                    s_rep = self.source_db.get_repository_from_handle(rh)
                    if s_rep:
                        scan_notes(s_rep.get_note_list())
                except Exception:
                    pass

        def scan_source(sh: SourceHandle | None) -> None:
            """Record a source the target tree lacks, with what it refers to."""
            if not sh or target_has_source(sh):
                return
            s_src = safe_get_source(self.source_db, sh)
            if s_src is not None and source_matcher.find(s_src)[0]:
                # Same source already in the tree: it is reused, not copied.
                matched_sources.add(sh)
                return
            missing["source"].add(sh)
            try:
                if s_src:
                    scan_notes(s_src.get_note_list())
                    scan_media(s_src.media_list)
                    for rref in s_src.reporef_list:
                        scan_repository(rref.get_reference_handle())
            except Exception:
                pass

        def scan_citation(ch: CitationHandle | None) -> None:
            """Record a citation the target tree lacks, with what it refers to."""
            if ch and ch not in missing["citation"] and not target_has_citation(ch):
                missing["citation"].add(ch)
                try:
                    s_cit = self.source_db.get_citation_from_handle(ch)
                    if s_cit:
                        scan_notes(s_cit.get_note_list())
                        scan_media(s_cit.media_list)
                        scan_source(s_cit.get_reference_handle())
                except Exception:
                    pass

        for p_obj in people_to_scan:
            scan_notes(p_obj.get_note_list())
            scan_media(p_obj.media_list)
            for ch in p_obj.get_citation_list():
                scan_citation(ch)

        for ch in extra_citations:
            scan_citation(ch)

        for eh in events_to_scan:
            try:
                s_evt = safe_get_event(self.source_db, eh)
                if s_evt:
                    scan_notes(s_evt.get_note_list())
                    scan_media(s_evt.media_list)
                    for ch in s_evt.get_citation_list():
                        scan_citation(ch)
            except Exception:
                pass

        # Alternate names, attributes, addresses and notes chosen in the
        # "Other Details" section.
        for key, val in self._resolutions.items():
            kind, _separator, raw_index = key.partition(":")
            if val != "source" or kind not in EXTRA_KINDS or not raw_index.isdigit():
                continue
            chosen = dict(extra_items(kind, self.source_person, self.source_db)).get(
                int(raw_index)
            )
            if chosen is None:
                continue
            if kind == "note":
                scan_notes([self.source_person.get_note_list()[int(raw_index)]])
            elif kind == "media":
                scan_later.append(self.source_person.get_media_list()[int(raw_index)])
            elif kind != "url":
                scan_notes(chosen.get_note_list())
                for ch in chosen.get_citation_list():
                    scan_citation(ch)

        for obj in scan_later:
            scan_notes(obj.get_note_list())
            for ch in obj.get_citation_list():
                scan_citation(ch)
            if hasattr(obj, "get_reference_handle"):
                # A media reference: the media itself, and the references'
                # attributes, may bring notes and citations too.
                scan_media([obj])
                for attribute in obj.get_attribute_list():
                    scan_notes(attribute.get_note_list())
                    for ch in attribute.get_citation_list():
                        scan_citation(ch)

        # Families chosen in the "Families" section: the events they would
        # bring and, for a family the tree lacks, the family's own notes and
        # citations.
        chosen_families = [
            key.partition(":")[2]
            for key, val in self._resolutions.items()
            if key.startswith("family:") and val == "source"
        ]
        if chosen_families and self.target_handle:
            entries = {
                entry["sf_handle"]: entry
                for entry in self.gwizard.family_compare(
                    self.source_handle, self.target_handle
                )
            }
            for sf_handle in chosen_families:
                entry = entries.get(sf_handle)
                if entry is None:
                    continue
                for event_handle in entry["event_handles"]:
                    event = safe_get_event(self.source_db, event_handle)
                    if event is not None:
                        scan_notes(event.get_note_list())
                        for ch in event.get_citation_list():
                            scan_citation(ch)
                if entry["tf_handle"] is None:
                    s_family = self.source_db.get_family_from_handle(sf_handle)
                    scan_notes(s_family.get_note_list())
                    for ch in s_family.get_citation_list():
                        scan_citation(ch)

        return {k: list(v) for k, v in missing.items()}

    def cb_apply(self, _button: Gtk.Button) -> None:
        """
        Run the apply step for the collected resolutions and close.
        """
        warnings = self._check_data_loss()
        if warnings:
            msg = _(
                "Accepting these changes would lose information already "
                "in your family tree:\n\n%s\n\n"
                "Continue anyway?"
            ) % "\n".join("• " + w for w in warnings)
            if not ask_copyable_question(_("Confirm Data Loss"), msg, parent=self):
                return

        missing = self._find_dangling_references()
        total_missing = sum(len(lst) for lst in missing.values())

        if total_missing > 0:
            details = []
            if missing["citation"]:
                details.append(_("%d Citations") % len(missing["citation"]))
            if missing["source"]:
                details.append(_("%d Sources") % len(missing["source"]))
            if missing["note"]:
                details.append(_("%d Notes") % len(missing["note"]))
            if missing["media"]:
                details.append(_("%d Media Records") % len(missing["media"]))
            if missing["repository"]:
                details.append(_("%d Repositories") % len(missing["repository"]))

            msg = _(
                "The data being merged contains references to external objects that "
                "do not exist in your family tree:\n\n"
                "%s\n\n"
                "To prevent broken links, these missing references must be imported "
                "along with your selected details. Do you confirm importing these "
                "missing references?"
            ) % ", ".join(details)

            pictures = media_note(
                [MediaHandle(h) for h in missing["media"]],
                self.source_db,
                self.target_db,
            )
            if pictures:
                msg += "\n\n" + pictures

            if self._matched_sources:
                count = len(self._matched_sources)
                msg += (
                    "\n\n"
                    + glocale.translation.ngettext(
                        "%d source already in your family tree will be reused "
                        "(matched by title, author and publication info).",
                        "%d sources already in your family tree will be reused "
                        "(matched by title, author and publication info).",
                        count,
                    )
                    % count
                )

            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.WARNING,
                buttons=Gtk.ButtonsType.YES_NO,
                text=_("Confirm Importing Missing References"),
            )
            dialog.format_secondary_text(msg)
            response = dialog.run()
            dialog.destroy()

            if response != Gtk.ResponseType.YES:
                return

        try:
            applied = self.gwizard.run_step(
                "apply",
                source_person_handle=self.source_handle,
                target_person_handle=self.target_handle,
                resolutions=self._resolutions,
                add_missing_relatives=self.add_missing_relatives,
            )
        except Exception as e:  # pragma: no cover
            # The apply runs in one database transaction that is rolled
            # back when an exception escapes, so nothing was changed.
            LOG.exception("Apply failed: %s", e)
            show_copyable_error(
                _("Merge failed"),
                _("No changes were made to your family tree.\n\n%s") % e,
                parent=self,
            )
            return
        if applied is False:
            show_copyable_error(
                _("Merge failed"),
                _("The selected person could not be found in your family tree."),
                parent=self,
            )
            return
        # The merge is saved; say which chosen relatives it left unlinked.
        problems = format_link_summary(self.gwizard.context.get("link_summary", []))
        if problems:
            WarningDialog(
                _("Some relationships were not linked"),
                # The dialog reads this text as Pango markup.
                GLib.markup_escape_text(problems),
                parent=self,
            )
        self.response(Gtk.ResponseType.OK)

    @property
    def add_missing_relatives(self) -> bool:
        """Return True when chosen relatives the tree lacks should be added."""
        return bool(self._relatives_check and self._relatives_check.get_active())

    def cb_cancel(self, _button: Gtk.Button) -> None:
        """Close the dialog without applying anything."""
        self.response(Gtk.ResponseType.CANCEL)
