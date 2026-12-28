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

"""Tests for CitationAttributesDialog and suggest_citation_attributes."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from unittest.mock import MagicMock, patch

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
from gramps.gen.db.utils import make_database
from gramps.gen.db.generic import DbWriteBase
from gramps.gen.db import DbTxn
from gramps.gen.lib import Source, Citation
from gramps.plugins.tool.gw_citationattributesdialog import (
    CitationAttributesDialog,
    auto_citation_attributes,
    suggest_citation_attributes,
    build_citation_attribute_rows,
)


# ------------------------------------------------------------
#
# FakeDbState
#
# ------------------------------------------------------------
class FakeDbState:
    """Stand-in for DbState holding only a database."""

    def __init__(self, db: DbWriteBase) -> None:
        """Keep the database."""
        self.db = db


# ------------------------------------------------------------
#
# CitationAttributesDialogTest
#
# ------------------------------------------------------------
class CitationAttributesDialogTest(unittest.TestCase):
    """Test CitationAttributesDialog suggestion engine, UI grid, hints, and apply logic."""

    def setUp(self) -> None:
        """Open in-memory databases for each test."""
        self.db: DbWriteBase = make_database("sqlite")
        self.db.load(":memory:")
        self.dbstate = FakeDbState(self.db)

    def tearDown(self) -> None:
        """Close the databases."""
        self.db.close()

    def test_suggest_citation_attributes_gps_matrix(self) -> None:
        """GPS matrix suggestions match genealogical evidence types according to standard."""
        # 1. Vital Certificate -> Original, Primary, Direct, QUAY 4(3)
        sug_cert = suggest_citation_attributes(
            "State Birth Certificate", "cert 402", "", 3
        )
        self.assertEqual(sug_cert["source_type"], "Original")
        self.assertEqual(sug_cert["info_type"], "Primary")
        self.assertEqual(sug_cert["evidence_type"], "Direct")
        self.assertEqual(sug_cert["quay"], "4(3)")

        # 2. Census database/index -> Derivative, Secondary, Direct, QUAY 2(-)
        sug_census = suggest_citation_attributes(
            "1900 US Federal Census Index", "p. 15", "", 2
        )
        self.assertEqual(sug_census["source_type"], "Derivative")
        self.assertEqual(sug_census["info_type"], "Secondary")
        self.assertEqual(sug_census["evidence_type"], "Direct")
        self.assertEqual(sug_census["quay"], "2(-)")

        # 3. Online tree -> Authored, Secondary, Indirect, QUAY 1(1)
        sug_tree = suggest_citation_attributes("FamilySearch Family Tree", "", "", 1)
        self.assertEqual(sug_tree["source_type"], "Authored")
        self.assertEqual(sug_tree["info_type"], "Secondary")
        self.assertEqual(sug_tree["evidence_type"], "Indirect")
        self.assertEqual(sug_tree["quay"], "1(1)")

        # FamilySearch record collections remain distinct from the tree.
        sug_fs_census = suggest_citation_attributes(
            "United States Census, 1910", "Entry for John Smith", "", 3
        )
        self.assertEqual(sug_fs_census["source_type"], "Original")
        self.assertEqual(sug_fs_census["info_type"], "Primary")

        sug_fs_index = suggest_citation_attributes(
            "United States Census, 1910", "", "FamilySearch database", 3
        )
        self.assertEqual(sug_fs_index["source_type"], "Derivative")
        self.assertEqual(sug_fs_index["info_type"], "Secondary")

        sug_member_tree = suggest_citation_attributes("Ancestry Member Tree", "", "", 3)
        self.assertEqual(sug_member_tree["source_type"], "Authored")
        self.assertEqual(sug_member_tree["evidence_type"], "Indirect")

        sug_memorial = suggest_citation_attributes(
            "Find a Grave Memorial", "Memorial ID 12345", "", 3
        )
        self.assertEqual(sug_memorial["source_type"], "Derivative")
        self.assertEqual(sug_memorial["info_type"], "Secondary")

        # 4. Cemetery database -> Derivative, Secondary, Direct, QUAY 2(-)
        sug_cem = suggest_citation_attributes("Find A Grave Memorial", "12345", "", 2)
        self.assertEqual(sug_cem["source_type"], "Derivative")
        self.assertEqual(sug_cem["info_type"], "Secondary")
        self.assertEqual(sug_cem["evidence_type"], "Direct")

        # 5. Compiled book/history -> Authored, Secondary, Indirect, QUAY 2(-)
        sug_book = suggest_citation_attributes(
            "History of Lincoln Family in America", "p. 100", "", 2
        )
        self.assertEqual(sug_book["source_type"], "Authored")
        self.assertEqual(sug_book["info_type"], "Secondary")
        self.assertEqual(sug_book["evidence_type"], "Indirect")

    def test_build_citation_attribute_rows(self) -> None:
        """Rows are created with current attributes and suggested GPS attributes."""
        with DbTxn("Create source and citation", self.db) as trans:
            src = Source()
            src.set_title("1900 Census Index")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("Page 12")
            cit.set_confidence_level(3)
            c_handle = self.db.add_citation(cit, trans)

        rows = build_citation_attribute_rows(self.db)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["citation_handle"], c_handle)
        self.assertEqual(row["suggested_src_type"], "Derivative")
        self.assertEqual(row["suggested_info_type"], "Secondary")
        self.assertEqual(row["suggested_ev_type"], "Direct")
        self.assertEqual(row["suggested_quay"], "2(-)")

    def test_auto_lowers_tree_confidence_only(self) -> None:
        """Online-tree citations drop to Low (1); others are never raised.

        This used to be the job of the Fix Citations step.
        """
        with DbTxn("Create sources and citations", self.db) as trans:
            handles = {}
            for title, confidence in (
                ("FamilySearch Family Tree", 3),
                ("Geni.com", 2),
                ("Birth Certificate", 2),
            ):
                src = Source()
                src.set_title(title)
                cit = Citation()
                cit.set_reference_handle(self.db.add_source(src, trans))
                cit.set_confidence_level(confidence)
                handles[title] = self.db.add_citation(cit, trans)

        auto_citation_attributes(self.db)

        def conf(title: str) -> int:
            """Return the confidence of the citation made for this title."""
            return self.db.get_citation_from_handle(
                handles[title]
            ).get_confidence_level()

        self.assertEqual(conf("FamilySearch Family Tree"), 1)
        self.assertEqual(conf("Geni.com"), 1)
        # A certificate suggests Very High, but confidence is never raised.
        self.assertEqual(conf("Birth Certificate"), 2)

    def test_build_rows_and_accept_hints(self) -> None:
        """Target textboxes start empty by default, and accept_hints populates them."""
        dlg = CitationAttributesDialog.__new__(CitationAttributesDialog)
        dlg.dbstate = self.dbstate
        dlg.row_targets = []

        entries = [
            {
                "citation_handle": "c1",
                "display_text": "Census Index (S0001)\nCitation: p. 12 (C0001) | Conf: 2",
                "suggested_src_type": "Derivative",
                "suggested_info_type": "Secondary",
                "suggested_ev_type": "Direct",
                "suggested_quay": "2(-)",
                "hint_text": "Census index (suggest Derivative, Secondary, Direct)",
            }
        ]

        grid_mock = MagicMock()
        with (
            patch(
                "gramps.plugins.tool.gw_citationattributesdialog.Gtk.Grid",
                return_value=grid_mock,
            ),
            patch(
                "gramps.plugins.tool.gw_citationattributesdialog.Gtk.Entry",
                side_effect=lambda: MagicMock(),
            ),
        ):
            dlg.build_rows(entries)

        self.assertEqual(len(dlg.row_targets), 1)
        target = dlg.row_targets[0]
        target["st_entry"].set_text.assert_called_with("")
        target["it_entry"].set_text.assert_called_with("")
        target["et_entry"].set_text.assert_called_with("")
        target["quay_entry"].set_text.assert_called_with("")

        # Simulate empty entries
        target["st_entry"].get_text.return_value = ""
        target["it_entry"].get_text.return_value = ""
        target["et_entry"].get_text.return_value = ""
        target["quay_entry"].get_text.return_value = ""

        with patch("gramps.plugins.tool.gw_citationattributesdialog.OkDialog"):
            dlg.cb_accept_hints(MagicMock())

        target["st_entry"].set_text.assert_called_with("Derivative")
        target["it_entry"].set_text.assert_called_with("Secondary")
        target["et_entry"].set_text.assert_called_with("Direct")
        target["quay_entry"].set_text.assert_called_with("2(-)")

    def test_cb_apply_commits_src_attributes_to_database(self) -> None:
        """Applying target entries saves SrcAttribute objects and confidence on citation."""
        with DbTxn("Create citation for apply", self.db) as trans:
            src = Source()
            src.set_title("Parish Register")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("Entry 50")
            c_handle = self.db.add_citation(cit, trans)

        dlg = CitationAttributesDialog.__new__(CitationAttributesDialog)
        dlg.dbstate = self.dbstate
        dlg.destroy = MagicMock()

        mock_st = MagicMock()
        mock_st.get_text.return_value = "Original"
        mock_it = MagicMock()
        mock_it.get_text.return_value = "Primary"
        mock_et = MagicMock()
        mock_et.get_text.return_value = "Direct"
        mock_qy = MagicMock()
        mock_qy.get_text.return_value = "4(3)"

        dlg.row_targets = [
            {
                "entry": {"citation_handle": c_handle},
                "st_entry": mock_st,
                "it_entry": mock_it,
                "et_entry": mock_et,
                "quay_entry": mock_qy,
            }
        ]

        with patch("gramps.plugins.tool.gw_citationattributesdialog.OkDialog"):
            dlg.cb_apply(MagicMock())

        updated_cit = self.db.get_citation_from_handle(c_handle)
        attr_dict = {
            str(a.get_type() or ""): str(a.get_value() or "")
            for a in (updated_cit.get_attribute_list() or [])
        }
        self.assertEqual(attr_dict.get("Source Type"), "Original")
        self.assertEqual(attr_dict.get("Information Type"), "Primary")
        self.assertEqual(attr_dict.get("Evidence Type"), "Direct")
        self.assertEqual(updated_cit.get_confidence_level(), 4)

    def test_dialog_dimensions_and_columns_and_footer(self) -> None:
        """Verify dialog is 35% wider, has 4 current attribute columns, no top header, and updated GPS footer."""
        with DbTxn("Create source and citation for dialog test", self.db) as trans:
            src = Source()
            src.set_title("Parish Register")
            s_handle = self.db.add_source(src, trans)

            cit = Citation()
            cit.set_reference_handle(s_handle)
            cit.set_page("Page 10")
            cit.set_confidence_level(3)
            self.db.add_citation(cit, trans)

        with (
            patch.object(CitationAttributesDialog, "set_default_size") as mock_set_size,
            patch.object(CitationAttributesDialog, "add_action_widget"),
            patch.object(CitationAttributesDialog, "add_button"),
            patch.object(CitationAttributesDialog, "get_content_area") as mock_content,
            patch(
                "gramps.plugins.tool.gw_citationattributesdialog.SelectableLabel"
            ) as mock_label_cls,
        ):
            mock_area = MagicMock()
            mock_content.return_value = mock_area
            dlg = CitationAttributesDialog(dbstate=self.dbstate)
            mock_set_size.assert_called_with(1285, 520)

            # Check that 10 column sizegroups exist
            self.assertEqual(len(dlg.column_sizegroups), 10)

            # Check target row contains the 4 current attribute labels
            self.assertEqual(len(dlg.row_targets), 1)
            target = dlg.row_targets[0]
            self.assertIn("curr_st_label", target)
            self.assertIn("curr_it_label", target)
            self.assertIn("curr_et_label", target)
            self.assertIn("curr_conf_label", target)

            # Check label calls to ensure top line "Assign Genealogical..." is NOT present
            # and bottom line has "Genealogical Proof Standard (GPS)"
            labels_created = [
                call.kwargs.get("label", "") for call in mock_label_cls.call_args_list
            ]
            self.assertFalse(
                any("Assign Genealogical" in text for text in labels_created)
            )
            self.assertTrue(
                any(
                    "Genealogical Proof Standard (GPS)" in text
                    for text in labels_created
                )
            )


# Test discovery imports every test module before running any, so take the
# fakes off Gtk again now that the GWizard modules are imported; other Gramps
# tests need the real widgets.  setUpModule puts them back for this module.
gwizard_gtk_fakes.uninstall()


if __name__ == "__main__":
    unittest.main()
