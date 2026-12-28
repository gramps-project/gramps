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

"""End-to-end tests for the GWizard Citation Fix: every step on one tree.

These replace the old ``gw_smoke_import.py`` and ``gw_run_e2e.py`` scripts,
so they run with the rest of the suite and fail the build when they break.
"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import importlib
import json
import shutil
import tempfile
import unittest
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps test modules: GTK test doubles (shared with the Media Fix tests)
#
# -------------------------------------------------------------------------
from gramps.plugins.tool.test import gwizard_gtk_fakes

# Install before importing a GWizard module, so its dialogs subclass the fakes.
Gtk = gwizard_gtk_fakes.install()


def setUpModule() -> None:
    """Put the fake widgets back on Gtk for this module's tests."""
    gwizard_gtk_fakes.install()


def tearDownModule() -> None:
    """Restore Gtk so other Gramps tests see the real widgets."""
    gwizard_gtk_fakes.uninstall()


# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.types import CitationHandle, RepositoryHandle, SourceHandle
from gramps.gen.db.utils import make_database
from gramps.gen.lib import (
    Address,
    Citation,
    Note,
    NoteType,
    RepoRef,
    Repository,
    Source,
)
from gramps.plugins.tool import gwizardcitationfix as fix
from gramps.plugins.tool.gw_repoconsolidatedialog import apply_repo_consolidations

CITATION_FIX_MODULES = (
    "gw_citationattributesdialog",
    "gw_goldstandardrepos",
    "gw_linkcitationmediadialog",
    "gw_notesfixdialog",
    "gw_repoconsolidatedialog",
    "gw_repomergedialog",
    "gw_sourcesfixdialog",
    "gw_unpackcitationsdialog",
    "gw_unpacksourcesdialog",
    "gwizardcitationfix",
    "gwizardcitationmediaengine",
    "gwizardcitationrepairengine",
    "gwizardcitationreport",
    "gwizardcitationshared",
)


# ------------------------------------------------------------
#
# ImportTest
#
# ------------------------------------------------------------
class ImportTest(unittest.TestCase):
    """Every Citation Fix module imports (catches NameErrors at import time)."""

    def test_every_module_imports(self) -> None:
        """Import each module in turn."""
        for name in CITATION_FIX_MODULES:
            with self.subTest(module=name):
                importlib.import_module("gramps.plugins.tool." + name)

    def test_no_plain_gtk_labels(self) -> None:
        """Dialog text uses the shared labels, so it can be copied.

        SelectableLabel, TableLabel and HeaderLabel (gwizard_mediafix_common)
        make the text selectable with the mouse; a plain Gtk.Label is not.
        """
        for name in CITATION_FIX_MODULES:
            module = importlib.import_module("gramps.plugins.tool." + name)
            with self.subTest(module=name):
                module_path = module.__file__
                if module_path is None:
                    self.fail(f"{module.__name__} has no file")
                with open(module_path, encoding="utf-8") as handle:
                    self.assertNotIn("Gtk.Label(", handle.read())


# ------------------------------------------------------------
#
# CitationFixEndToEndTest
#
# ------------------------------------------------------------
class CitationFixEndToEndTest(unittest.TestCase):
    """Run every automatic step on a small tree with typical problems."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.tree_dir = tempfile.mkdtemp()
        self.db = make_database("sqlite")
        self.db.load(self.tree_dir)
        self._build_tree()

    def tearDown(self) -> None:
        """Close the databases and delete the temporary files."""
        self.db.close()
        shutil.rmtree(self.tree_dir, ignore_errors=True)

    # -- test data --------------------------------------------------------
    def _build_tree(self) -> None:
        """Add repositories, sources, citations and notes with known problems."""
        db = self.db
        with DbTxn("Setup", db) as trans:
            registries = self._repository(
                "Local Government and Municipal Registries "
                "(Genoa, IT / Broward County, FL)",
                trans,
            )
            nara = self._repository(
                "The National Archives and Records Administration (NARA)", trans
            )

            def source(
                title: str,
                repo: RepositoryHandle | None = None,
                author: str = "",
                pub: str = "",
            ) -> SourceHandle:
                """Add a source, optionally in a repository, and return its handle."""
                src = Source()
                src.set_title(title)
                src.set_author(author)
                src.set_publication_info(pub)
                if repo:
                    ref = RepoRef()
                    ref.set_reference_handle(repo)
                    src.add_repo_reference(ref)
                return db.add_source(src, trans)

            def citation(
                src: SourceHandle,
                page: str = "",
                conf: int = 2,
                notes: list[str] | tuple[str, ...] = (),
            ) -> CitationHandle:
                """
                Add a citation of a source, with optional notes, and return its handle.
                """
                cit = Citation()
                cit.set_reference_handle(src)
                cit.set_page(page)
                cit.set_confidence_level(conf)
                for text in notes:
                    note = Note()
                    note.set(text)
                    note.set_type(NoteType.CITATION)
                    cit.add_note(db.add_note(note, trans))
                return db.add_citation(cit, trans)

            # Duplicate sources with different text in their fields.
            pa1 = source(
                "Pennsylvania, U.S., Marriages, 1852-1968",
                nara,
                author="Ancestry.com",
                pub="Provo, UT",
            )
            pa2 = source(
                "Pennsylvania, Marriages, 1852-1968",
                nara,
                author="FamilySearch",
                pub="Salt Lake City",
            )
            citation(pa1, "Vol 1")
            citation(pa2, "Vol 2")
            citation(pa1, "Exact duplicate")
            citation(pa1, "Exact duplicate")
            # A title that mixes repository, source and labels.
            source(
                "Newspapers.com Obituary Index, 1800s-current "
                "(Repository: Newspapers.com, Source: Obituary Index)"
            )
            # An online tree source with conflated citation pages.
            tree = source("FamilySearch Family Tree", registries)
            for number in range(3):
                citation(
                    tree,
                    "(accessed 12 Jul 2026), entry for Person%d, person ID ABC-%d."
                    % (number, number),
                    conf=3,
                )
            grave = source("U.S., Find A Grave Index", nara)
            citation(
                grave,
                "",
                notes=["https://www.familysearch.org/ark:/61903/1:1:XYZ?view=index"],
            )
            citation(
                grave,
                "Entry for Edward https://www.familysearch.org/ark:/61903/1:1:QQQ "
                "accessed 3 Jan 2020",
                notes=["https://www.familysearch.org/ark:/61903/1:1:QQQ"],
            )
            citation(source("JaneSmith - MorettiFAMILY TREE.jpg", nara), "")
            for text in (
                "Records not imported into REPO (repository) Gramps ID "
                "R00001:ADDR element ignored 'x'",
                "   ",
                "  padded  ",
            ):
                note = Note()
                note.set(text)
                db.add_note(note, trans)

    def _repository(self, name: str, trans: Any) -> RepositoryHandle:
        """Add a repository with this name and return its handle."""
        repo = Repository()
        repo.set_name(name)
        address = Address()
        address.set_street(name)
        repo.add_address(address)
        return self.db.add_repository(repo, trans)

    def _snapshot(self) -> dict[str, list[str]]:
        """Return every source, citation, repository and note, serialized."""
        out = {}
        for name, iterate in (
            ("source", self.db.iter_sources),
            ("citation", self.db.iter_citations),
            ("repository", self.db.iter_repositories),
            ("note", self.db.iter_notes),
        ):
            out[name] = sorted(
                json.dumps(obj.serialize(), sort_keys=True, default=str)
                for obj in iterate()
            )
        return out

    def _run_all_steps(self) -> list[str]:
        """Run every automatic step and return their messages."""
        return [fix.run_auto_layer(layer, self.db) for layer in fix.AUTO_STEP_LAYERS]

    # -- tests -----------------------------------------------------------
    def test_each_step_is_one_undo(self) -> None:
        """A step that changes the tree is reverted completely by one undo."""
        for layer in fix.AUTO_STEP_LAYERS:
            with self.subTest(step=layer):
                before = self._snapshot()
                fix.run_auto_layer(layer, self.db)
                if self._snapshot() == before:
                    continue  # nothing to do, so nothing to undo
                self.assertTrue(self.db.undo())
                self.assertEqual(self._snapshot(), before)
                self.assertTrue(self.db.redo())

    def test_results(self) -> None:
        """The steps fix the problems in the test tree."""
        self._run_all_steps()
        titles = sorted(src.get_title() for src in self.db.iter_sources())
        self.assertIn("Obituary Index, 1800s-current", titles)
        # The two Pennsylvania marriage sources were merged into one.
        self.assertEqual(sum(1 for t in titles if t.startswith("Pennsylvania")), 1)
        self.assertEqual(
            sum(
                1
                for citation in self.db.iter_citations()
                if citation.get_page() == "Exact duplicate"
            ),
            1,
        )
        notes = [str(note.get()) for note in self.db.iter_notes()]
        self.assertNotIn("   ", notes)
        self.assertNotIn("  padded  ", notes)
        self.assertIn("padded", notes)
        self.assertFalse(any("ADDR element ignored" in note for note in notes))

    def test_second_run_changes_nothing(self) -> None:
        """Running every step again finds nothing more to do."""
        self._run_all_steps()
        snapshot = self._snapshot()
        self._run_all_steps()
        self.assertEqual(self._snapshot(), snapshot)

    def test_repository_merge_chain_and_cycle(self) -> None:
        """A -> B -> C ends in C; X <-> Y merges nothing and loses nothing."""
        with DbTxn("Setup", self.db) as trans:
            chain = [self._repository(name, trans) for name in ("A1", "B2", "C3")]
            cycle = [self._repository(name, trans) for name in ("X4", "Y5")]
        result = apply_repo_consolidations(
            self.db, [(chain[0], chain[1]), (chain[1], chain[2])]
        )
        self.assertEqual(result["merged"], 2)
        self.assertEqual(
            [self.db.has_repository_handle(h) for h in chain], [False, False, True]
        )
        result = apply_repo_consolidations(
            self.db, [(cycle[0], cycle[1]), (cycle[1], cycle[0])]
        )
        self.assertEqual((result["merged"], result["errors"]), (0, []))
        self.assertTrue(all(self.db.has_repository_handle(h) for h in cycle))


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
gwizard_gtk_fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
