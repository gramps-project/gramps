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

"""Database repair engine for the GWizard Citation Fix tool (no GUI)."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import logging
from collections import defaultdict
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db import DbReadBase, DbTxn, DbWriteBase
from gramps.gen.errors import HandleError, MergeError
from gramps.gen.lib import (
    Citation,
    Note,
    NoteType,
    Repository,
    RepositoryType,
    RepoRef,
    Url,
    UrlType,
)
from gramps.gen.types import (
    RepositoryHandle,
    SourceHandle,
)
from gramps.plugins.tool.gw_goldstandardrepos import GoldStandardRepositories
from gramps.plugins.tool.gwizardcitationshared import (
    clean_source_title,
    detect_title_elements,
    golden_repository_for,
    normalize_repo_name,
    split_conflated_title,
    unpacked_abbreviation,
)

_ = glocale.translation.sgettext
LOG = logging.getLogger(__name__)


def merge_citation_in_trans(
    db: DbWriteBase, keeper: Citation, duplicate: Citation, trans: Any
) -> None:
    """
    Merge duplicate into keeper inside an open transaction.

    Gramps' MergeCitationQuery opens its own transaction, so it can't be
    used while one is already open. This does the same work (keep the
    merged citation, point every reference at it, remove the duplicate)
    in the caller's transaction, so Gramps' own merge code stays unchanged.
    An object the reference map lists but that doesn't actually refer to
    the duplicate is skipped with a logged warning, where Gramps would stop
    with an assertion error and undo the whole step.
    """
    new_handle = keeper.get_handle()
    old_handle = duplicate.get_handle()
    keeper.merge(duplicate)
    db.commit_citation(keeper, trans)
    for class_name, handle in db.find_backlink_handles(old_handle):
        name = class_name.lower()
        getter = getattr(db, "get_%s_from_handle" % name, None)
        commit = getattr(db, "commit_%s" % name, None)
        if getter is None or commit is None:
            raise MergeError(
                "Encounter an object of type %s that has "
                "a citation reference." % class_name
            )
        try:
            obj = getter(handle)
        except HandleError:
            obj = None
        if obj is None:
            LOG.warning(
                "Citation merge: %s %s, listed as referring to citation %s, "
                "is missing; skipped (run Check and Repair Database)",
                class_name,
                handle,
                duplicate.get_gramps_id(),
            )
            continue
        is_note = class_name == "Note"
        if is_note:
            refers = obj.has_handle_reference("Citation", old_handle)
        else:
            refers = obj.has_citation_reference(old_handle)
        if not refers:
            # Gramps' reference map lists this object, but the object itself
            # doesn't refer to the duplicate: the map is out of step with the
            # records. Nothing to change here, so skip it; Check and Repair
            # Database rebuilds the map.
            LOG.warning(
                "Citation merge: %s %s is listed as referring to citation %s "
                "but does not; skipped (run Check and Repair Database)",
                class_name,
                obj.get_gramps_id(),
                duplicate.get_gramps_id(),
            )
            continue
        if is_note:
            obj.replace_handle_reference("Citation", old_handle, new_handle)
        else:
            obj.replace_citation_references(old_handle, new_handle)
        commit(obj, trans)
    db.remove_citation(old_handle, trans)


# Gold-standard "type" text -> Gramps repository type constant.
_GOLD_REPO_TYPES = {
    "Web site": RepositoryType.WEBSITE,
    "Archive": RepositoryType.ARCHIVE,
    "Library": RepositoryType.LIBRARY,
    "Collection": RepositoryType.COLLECTION,
    "Government Office": RepositoryType.ARCHIVE,
}


# ------------------------------------------------------------
#
# GWizardCitationRepairEngine
#
# ------------------------------------------------------------
class GWizardCitationRepairEngine:
    """Safe database transformations for each step of the citation fix tool.

    Every public method that changes the database does so inside one
    DbTxn, so a whole step can be undone with Edit > Undo. Methods that
    take a ``trans`` argument join that transaction instead of opening
    their own, so callers can group several operations into one undo.
    """

    last_abbreviations_updated: int = 0

    # ------------------------------------------------------------
    # Citation reuse: exact duplicate citations
    # ------------------------------------------------------------
    @staticmethod
    def _freeze_serialized(value: Any) -> Any:
        """Convert nested serialized lists to tuples for use in keys."""
        if isinstance(value, (list, tuple)):
            return tuple(
                GWizardCitationRepairEngine._freeze_serialized(item) for item in value
            )
        return value

    @staticmethod
    def _citation_key(citation: Citation) -> tuple[Any, ...]:
        """Return the complete evidence key used for safe citation reuse."""
        return (
            citation.get_reference_handle(),
            citation.get_page(),
            GWizardCitationRepairEngine._freeze_serialized(
                citation.get_date_object().serialize()
            ),
            citation.get_confidence_level(),
            citation.get_privacy(),
            tuple(sorted(citation.get_note_list())),
            tuple(
                sorted(
                    GWizardCitationRepairEngine._freeze_serialized(ref.serialize())
                    for ref in citation.get_media_list()
                )
            ),
            tuple(
                sorted(
                    GWizardCitationRepairEngine._freeze_serialized(attr.serialize())
                    for attr in citation.get_attribute_list()
                )
            ),
        )

    def plan_exact_citation_reuse(self, db: DbReadBase) -> list[dict[str, str]]:
        """Return exact duplicate citations that can safely share one record."""
        groups: dict[tuple[Any, ...], list[Citation]] = defaultdict(list)
        for citation in db.iter_citations():
            groups[self._citation_key(citation)].append(citation)
        plan: list[dict[str, str]] = []
        for citations in groups.values():
            if len(citations) < 2:
                continue
            citations.sort(key=lambda citation: str(citation.get_gramps_id() or ""))
            keeper = citations[0]
            for duplicate in citations[1:]:
                plan.append(
                    {
                        "keeper_handle": keeper.get_handle(),
                        "duplicate_handle": duplicate.get_handle(),
                    }
                )
        return plan

    def reuse_exact_citations(self, db: DbWriteBase, trans: Any = None) -> int:
        """Merge exact duplicate citations in the supplied transaction."""
        plan = self.plan_exact_citation_reuse(db)
        if not plan:
            return 0
        if trans is None:
            with DbTxn(_("Reuse Exact Citations"), db) as new_trans:
                return self.reuse_exact_citations(db, new_trans)
        merged = 0
        for entry in plan:
            keeper = db.get_citation_from_handle(entry["keeper_handle"])
            duplicate = db.get_citation_from_handle(entry["duplicate_handle"])
            if keeper is None or duplicate is None:
                continue
            merge_citation_in_trans(db, keeper, duplicate, trans)
            merged += 1
        return merged

    # ------------------------------------------------------------
    # Step 1: unpack conflated source titles
    # ------------------------------------------------------------
    def plan_unpack_conflated_sources(self, db: DbReadBase) -> list[dict[str, Any]]:
        """Return the proposed splits without touching the database."""
        plan: list[dict[str, Any]] = []
        for source in db.iter_sources():
            title = str(source.get_title() or "")
            if len(detect_title_elements(title)) < 2:
                continue
            result = split_conflated_title(title)
            if result is None:
                continue
            plan.append(
                {
                    "handle": source.get_handle(),
                    "gramps_id": str(source.get_gramps_id() or ""),
                    "old_title": title,
                    "repo_name": result["repo_name"],
                    "new_title": result["new_title"],
                    "moved_text": result["moved_text"],
                    "apply": True,
                }
            )
        # Titles with markup, citation-style quotes or a bare website address
        # are cleaned too, for sources the split above did not already plan.
        planned = {str(item["handle"]) for item in plan}
        for source in db.iter_sources():
            handle = str(source.get_handle())
            if handle in planned:
                continue
            old_title = str(source.get_title() or "")
            new_title, moved, repo_name, reason = clean_source_title(old_title)
            if not new_title and not moved and not repo_name:
                continue
            plan.append(
                {
                    "handle": handle,
                    "gramps_id": str(source.get_gramps_id() or ""),
                    "old_title": old_title,
                    "repo_name": repo_name,
                    "new_title": new_title or old_title.strip(),
                    "moved_text": moved,
                    "reason": reason,
                    "apply": True,
                }
            )
        return plan

    def apply_unpack_plan(self, db: DbWriteBase, plan: list[dict[str, Any]]) -> int:
        """Apply the entries of an unpack plan that are marked ``apply``."""
        return self.apply_unpack_entries(
            db, [entry for entry in plan if entry.get("apply", True)]
        )

    def apply_unpack_entries(
        self, db: DbWriteBase, entries: list[dict[str, Any]], trans: Any = None
    ) -> int:
        """Apply unpack entries; the one implementation used by every caller.

        Each entry holds ``handle`` and any of ``repo_name``, ``new_title``
        and ``moved_text``. A blank field is left alone, so the review
        dialog (which may leave some target columns empty) and the
        no-review path behave identically. Returns the number of sources
        changed.
        """
        if trans is None:
            self.last_abbreviations_updated = 0
            with DbTxn(_("Unpack Conflated Source"), db) as new_trans:
                return self.apply_unpack_entries(db, entries, new_trans)
        repo_map: dict[str, RepositoryHandle] = {}
        for repo in db.iter_repositories():
            key = normalize_repo_name(str(repo.get_name() or ""))
            if key:
                repo_map.setdefault(key, repo.get_handle())

        count = 0
        for entry in entries:
            repo_name = str(entry.get("repo_name") or "").strip()
            new_title = str(entry.get("new_title") or "").strip()
            moved = str(entry.get("moved_text") or "").strip()
            if not repo_name and not new_title and not moved:
                continue
            source = db.get_source_from_handle(entry["handle"])
            if source is None:
                continue
            before = source.serialize()
            # A title-only entry (markup or quotes) has no repository.
            if repo_name:
                key = normalize_repo_name(repo_name)
                repo_handle = repo_map.get(key)
                if not repo_handle:
                    repo_handle = self._create_repository(db, repo_name, trans)
                    repo_map[key] = repo_handle
                linked = any(
                    ref.get_reference_handle() == repo_handle
                    for ref in source.get_reporef_list()
                )
                if not linked:
                    repo_ref = RepoRef()
                    repo_ref.set_reference_handle(repo_handle)
                    source.add_repo_reference(repo_ref)
            if new_title:
                new_abbrev = unpacked_abbreviation(
                    str(source.get_abbreviation() or ""),
                    str(source.get_title() or ""),
                    new_title,
                    repo_name,
                )
                source.set_title(new_title)
                if new_abbrev is not None:
                    source.set_abbreviation(new_abbrev)
                    self.last_abbreviations_updated += 1
            if moved:
                pubinfo = str(source.get_publication_info() or "").strip()
                source.set_publication_info(
                    "%s; %s" % (pubinfo, moved) if pubinfo else moved
                )
            if source.serialize() == before:
                continue  # already unpacked; leave it alone
            db.commit_source(source, trans)
            count += 1
        return count

    def unpack_conflated_sources(self, db: DbWriteBase) -> int:
        """Plan and apply the unpack step with no review."""
        return self.apply_unpack_plan(db, self.plan_unpack_conflated_sources(db))

    @staticmethod
    def _create_repository(db: DbWriteBase, name: str, trans: Any) -> RepositoryHandle:
        """Add a repository, filling type and URL for gold-standard names."""
        repo = Repository()
        repo.set_name(name)
        gold = GoldStandardRepositories.get_by_name(name)
        if gold:
            repo_type = _GOLD_REPO_TYPES.get(gold.get("type", ""))
            if repo_type is not None:
                repo.set_type(repo_type)
            if str(gold.get("url") or "").startswith(("http://", "https://")):
                url = Url()
                url.set_path(gold["url"])
                url.set_type(UrlType.WEB_HOME)
                repo.add_url(url)
        db.add_repository(repo, trans)
        return repo.get_handle()

    # ------------------------------------------------------------
    # Step 2: repositories
    # ------------------------------------------------------------
    def merge_repositories(
        self,
        db: DbWriteBase,
        keeper_handle: RepositoryHandle,
        discard_handle: RepositoryHandle,
        trans: Any = None,
    ) -> bool:
        """Merge one repository into another, re-pointing sources and note links."""
        if trans is None:
            with DbTxn(_("Merge repositories"), db) as new_trans:
                return self.merge_repositories(
                    db, keeper_handle, discard_handle, new_trans
                )
        if keeper_handle == discard_handle:
            return False
        keeper = db.get_repository_from_handle(keeper_handle)
        discard = db.get_repository_from_handle(discard_handle)
        if keeper is None or discard is None:
            return False
        for _cls, source_handle in list(
            db.find_backlink_handles(discard_handle, ["Source"])
        ):
            source = db.get_source_from_handle(source_handle)
            if source is not None:
                source.replace_repo_references(discard_handle, keeper_handle)
                db.commit_source(source, trans)
        # Notes can link to a repository from their text.
        for _cls, note_handle in list(
            db.find_backlink_handles(discard_handle, ["Note"])
        ):
            note = db.get_note_from_handle(note_handle)
            if note is not None:
                note.replace_handle_reference(
                    "Repository", discard_handle, keeper_handle
                )
                db.commit_note(note, trans)
        keeper.merge(discard)
        db.commit_repository(keeper, trans)
        db.remove_repository(discard_handle, trans)
        return True

    def apply_gold_standard_details(self, db: DbWriteBase, trans: Any = None) -> int:
        """Give repositories matching the golden list its type and web address.

        GEDCOM carries no repository type, so imported repositories all start
        as Gramps' default (Library). Only that default is replaced; a type
        you chose yourself is never overwritten, and existing URLs are kept.
        """
        if trans is None:
            with DbTxn(_("Apply Gold Standard Repository Details"), db) as new_trans:
                return self.apply_gold_standard_details(db, new_trans)
        catalog = {
            normalize_repo_name(entry["name"]): entry
            for entry in GoldStandardRepositories.get_all()
        }
        changed = 0
        for repo in list(db.iter_repositories()):
            entry = catalog.get(normalize_repo_name(str(repo.get_name() or "")))
            if entry is None:
                continue
            modified = False
            wanted = _GOLD_REPO_TYPES.get(entry.get("type", ""))
            if (
                wanted is not None
                and repo.get_type().value == RepositoryType.LIBRARY
                and wanted != RepositoryType.LIBRARY
            ):
                repo.set_type(wanted)
                modified = True
            url_text = str(entry.get("url") or "")
            if url_text.startswith(("http://", "https://")) and not repo.get_url_list():
                url = Url()
                url.set_path(url_text)
                url.set_type(UrlType.WEB_HOME)
                repo.add_url(url)
                modified = True
            if modified:
                db.commit_repository(repo, trans)
                changed += 1
        return changed

    def reassign_source_repositories(
        self, db: DbWriteBase, changes: list[dict[str, str]], trans: Any = None
    ) -> tuple[int, int]:
        """Point individual sources at the repositories chosen for them.

        Each change is ``{"source_handle", "old_repo_handle", "target_name"}``.
        ``old_repo_handle`` is the repository the row currently shows (empty
        for a source that has none). The target repository is found by name
        (ignoring case and punctuation) and created, with the type and web
        address from the golden list, when it does not exist yet.

        Returns ``(sources changed, repositories created)``.
        """
        if trans is None:
            with DbTxn(_("Change Source Repositories"), db) as new_trans:
                return self.reassign_source_repositories(db, changes, new_trans)
        repo_map: dict[str, RepositoryHandle] = {}
        for repo in db.iter_repositories():
            key = normalize_repo_name(str(repo.get_name() or ""))
            if key:
                repo_map.setdefault(key, repo.get_handle())

        changed = 0
        created = 0
        moved_to: dict[RepositoryHandle, set[RepositoryHandle]] = defaultdict(set)
        self.last_repositories_folded = 0
        for change in changes:
            target = str(change.get("target_name") or "").strip()
            if not target:
                continue
            source = db.get_source_from_handle(change["source_handle"])
            if source is None:
                continue
            key = normalize_repo_name(target)
            new_handle = repo_map.get(key)
            if not new_handle:
                new_handle = self._create_repository(db, target, trans)
                repo_map[key] = new_handle
                created += 1
            old_handle = RepositoryHandle(str(change.get("old_repo_handle") or ""))
            if old_handle == new_handle:
                continue
            current = [ref.get_reference_handle() for ref in source.get_reporef_list()]
            if old_handle and old_handle in current:
                source.replace_repo_references(old_handle, new_handle)
                moved_to[old_handle].add(new_handle)
            elif new_handle not in current:
                repo_ref = RepoRef()
                repo_ref.set_reference_handle(new_handle)
                source.add_repo_reference(repo_ref)
            else:
                continue
            db.commit_source(source, trans)
            changed += 1
        self.last_repositories_folded = self._fold_emptied_repositories(
            db, moved_to, trans
        )
        return changed, created

    def _fold_emptied_repositories(
        self,
        db: DbWriteBase,
        moved_to: dict[RepositoryHandle, set[RepositoryHandle]],
        trans: Any,
    ) -> int:
        """Merge repositories left empty by a reassignment into their target.

        A repository is folded only when every source moved off it went to
        one repository, no source still points at it, and its name plainly
        is that gold-standard repository ("The National Archives and Records
        Administration (NARA)" into "National Archives and Records
        Administration (NARA)"). Its notes, addresses and web links move to
        the target, and an address that only repeats the name is dropped.
        Moving the last source off "Ancestry.com" to "FamilySearch" leaves
        Ancestry.com alone.

        :returns: the number of repositories folded.
        """
        # Imported here: the consolidate dialog imports this engine.
        from gramps.plugins.tool.gw_repoconsolidatedialog import (
            _tidy_keeper_address,
        )

        folded = 0
        for old_handle, targets in moved_to.items():
            if len(targets) != 1:
                continue
            target_handle = next(iter(targets))
            if list(db.find_backlink_handles(old_handle, ["Source"])):
                continue
            old_repo = db.get_repository_from_handle(old_handle)
            target_repo = db.get_repository_from_handle(target_handle)
            if old_repo is None or target_repo is None:
                continue
            target_name = str(target_repo.get_name() or "")
            if golden_repository_for(str(old_repo.get_name() or "")) != target_name:
                continue
            if self.merge_repositories(db, target_handle, old_handle, trans):
                _tidy_keeper_address(db, target_handle, trans)
                folded += 1
        return folded

    # ------------------------------------------------------------
    # Step 3: sources
    # ------------------------------------------------------------
    def merge_sources(
        self,
        db: DbWriteBase,
        keeper_handle: SourceHandle,
        discard_handle: SourceHandle,
        trans: Any = None,
    ) -> bool:
        """Merge one source into another, re-pointing citations and note links."""
        if trans is None:
            with DbTxn(_("Merge sources"), db) as new_trans:
                return self.merge_sources(db, keeper_handle, discard_handle, new_trans)
        if keeper_handle == discard_handle:
            return False
        try:
            keeper = db.get_source_from_handle(keeper_handle)
        except HandleError:
            keeper = None
        try:
            discard = db.get_source_from_handle(discard_handle)
        except HandleError:
            discard = None
        if keeper is None or discard is None:
            return False
        for _cls, citation_handle in list(
            db.find_backlink_handles(discard_handle, ["Citation"])
        ):
            citation = db.get_citation_from_handle(citation_handle)
            if citation is not None:
                citation.set_reference_handle(keeper_handle)
                db.commit_citation(citation, trans)
        # Notes can link to a source from their text.
        for _cls, note_handle in list(
            db.find_backlink_handles(discard_handle, ["Note"])
        ):
            note = db.get_note_from_handle(note_handle)
            if note is not None:
                note.replace_handle_reference("Source", discard_handle, keeper_handle)
                db.commit_note(note, trans)
        keeper.merge(discard)
        # Source.merge keeps notes, media, tags and repositories but not the
        # text fields, so fill any the keeper lacks from the discarded source.
        if not str(keeper.get_author() or "").strip() and discard.get_author():
            keeper.set_author(discard.get_author())
        if (
            not str(keeper.get_publication_info() or "").strip()
            and discard.get_publication_info()
        ):
            keeper.set_publication_info(discard.get_publication_info())
        if (
            not str(keeper.get_abbreviation() or "").strip()
            and discard.get_abbreviation()
        ):
            keeper.set_abbreviation(discard.get_abbreviation())
        # Where both sources had text and it differs, the discarded wording
        # would vanish. Keep it in a note on the surviving source instead.
        self._keep_conflicting_source_text(db, keeper, discard, trans)
        LOG.info(
            "Merged source %s '%s' into %s '%s'",
            discard.get_gramps_id(),
            discard.get_title(),
            keeper.get_gramps_id(),
            keeper.get_title(),
        )
        db.commit_source(keeper, trans)
        db.remove_source(discard_handle, trans)
        return True

    @staticmethod
    def _keep_conflicting_source_text(
        db: DbWriteBase, keeper: Any, discard: Any, trans: Any
    ) -> bool:
        """Add a note to ``keeper`` holding discarded text that differs.

        Compares author, publication info and abbreviation (ignoring case
        and spacing). Nothing is added when the fields agree or when the
        keeper had no text of its own (that case is copied across instead).
        Returns True when a note was added.
        """

        def squash(text: Any) -> str:
            """Return the text with spaces collapsed and case folded."""
            return " ".join(str(text or "").split()).casefold()

        fields = (
            (_("Author"), keeper.get_author, discard.get_author),
            (
                _("Publication info"),
                keeper.get_publication_info,
                discard.get_publication_info,
            ),
            (_("Abbreviation"), keeper.get_abbreviation, discard.get_abbreviation),
        )
        lost: list[str] = []
        for label, get_keep, get_drop in fields:
            kept_text = " ".join(str(get_keep() or "").split())
            dropped_text = " ".join(str(get_drop() or "").split())
            if dropped_text and kept_text and squash(kept_text) != squash(dropped_text):
                lost.append("%s: %s" % (label, dropped_text))
        if not lost:
            return False
        text = str(
            _(
                "Merged from source %(gid)s '%(title)s'. Text not kept in "
                "the fields above:\n%(lost)s"
            )
        ) % {
            "gid": str(discard.get_gramps_id() or ""),
            "title": str(discard.get_title() or ""),
            "lost": "\n".join(lost),
        }
        for note_handle in keeper.get_note_list():
            existing = db.get_note_from_handle(note_handle)
            if existing is not None and existing.get() == text:
                return False
        note = Note()
        note.set(text)
        note.set_type(NoteType.SOURCE)
        keeper.add_note(db.add_note(note, trans))
        return True

    # ------------------------------------------------------------
    # Step: media to citation linking & auditing
    # ------------------------------------------------------------
    def plan_link_citation_media(self, db: DbReadBase) -> list[dict[str, Any]]:
        """Collect all candidate media-to-citation link operations across all sources."""
        from .gwizardcitationmediaengine import (
            find_promotable_gallery_media,
            find_unpackable_source_media,
            find_orphan_media_matches,
        )

        plan: list[dict[str, Any]] = []
        plan.extend(find_promotable_gallery_media(db))
        plan.extend(find_unpackable_source_media(db))
        plan.extend(find_orphan_media_matches(db))
        return plan

    def auto_link_citation_media(self, db: DbWriteBase, min_score: int = 70) -> int:
        """Automatically link high-confidence, non-conflicting media to citations.

        Only links with score >= min_score and zero conflicts are applied.
        One DbTxn, single undo.
        """
        from .gwizardcitationmediaengine import (
            apply_promote_media_to_citation,
            apply_unpack_source_media,
            apply_link_media_to_citation,
        )

        plan = self.plan_link_citation_media(db)
        linked_count = 0
        with DbTxn(_("Link Media to Citations"), db) as trans:
            for item in plan:
                compat = item.get("compatibility")
                if not compat or not compat.is_match or compat.conflicts:
                    continue
                if compat.score < min_score:
                    continue

                action = item.get("action", "")
                c_h = item.get("citation_handle", "")
                m_h = item.get("media_handle", "")
                success = False

                if action in ("promote_from_person", "promote_from_event"):
                    success = apply_promote_media_to_citation(
                        db,
                        trans,
                        c_h,
                        m_h,
                        detach_from_owner=False,
                        owner_type=item.get("owner_type", ""),
                        owner_handle=item.get("owner_handle", ""),
                    )
                elif action == "unpack_from_source":
                    success = apply_unpack_source_media(
                        db,
                        trans,
                        source_handle=item.get("owner_handle", ""),
                        citation_handle=c_h,
                        media_handle=m_h,
                        detach_from_source=False,
                    )
                elif action == "link_orphan":
                    success = apply_link_media_to_citation(db, trans, c_h, m_h)

                if success:
                    linked_count += 1

        return linked_count
