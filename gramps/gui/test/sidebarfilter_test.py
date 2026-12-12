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
"""Keep unfinished native filter controls separate between research tasks."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Atk", "1.0")
from gi.repository import Atk, Gtk, Pango

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.db import DbTxn
from gramps.gen.dbstate import DbState
from gramps.gen.filters import FilterList, GenericFilterFactory
from gramps.gen.lib import Tag
from gramps.gui.filters import sidebar
from gramps.gui.widgets.grampletbar import GrampletBar
from gramps.plugins.db.dbapi.sqlite import SQLite


# -------------------------------------------------------------------------
# SidebarFilterTaskTest
# -------------------------------------------------------------------------
@unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
class SidebarFilterTaskTest(unittest.TestCase):
    """Test real form widgets with no automatic filter application or saved writes."""

    def setUp(self) -> None:
        """Create a temporary empty tree and independent apply callback."""
        self.directory = TemporaryDirectory()
        (Path(self.directory.name) / "name.txt").write_text(
            "Filter test", encoding="utf-8"
        )
        self.database = SQLite()
        self.database.load(self.directory.name)
        custom = FilterList(str(Path(self.directory.name) / "filters.xml"))
        custom.load()
        filters_patch = patch("gramps.gen.filters.CustomFilters", custom)
        filters_patch.start()
        self.addCleanup(filters_patch.stop)
        self.state = DbState()
        self.state.db = self.database
        self.ui = Mock()
        self.ui.get_active.return_value = None
        self.ui.window = Gtk.Window()
        self.applied = Mock()
        self.forms: list[Any] = []

    def tearDown(self) -> None:
        """Release the widgets and temporary tree."""
        for form in self.forms:
            form.get_widget().destroy()
        self.ui.window.destroy()
        self.database.close()
        self.directory.cleanup()

    def form(self, kind: str) -> Any:
        """Create a native sidebar filter with its original input controls."""
        form = getattr(sidebar, kind + "SidebarFilter")(
            self.state, self.ui, self.applied
        )
        self.forms.append(form)
        return form

    def test_all_native_filters_restore_without_applying(self) -> None:
        """Every native record filter restores its controls without running Find."""
        for kind in (
            "Person",
            "Family",
            "Event",
            "Source",
            "Citation",
            "Place",
            "Media",
            "Repo",
            "Note",
            "DNATest",
            "DNAMatch",
        ):
            with self.subTest(kind=kind):
                form = self.form(kind)
                self.assertTrue(form.clear_btn.get_accessible().get_name())
                self.assertEqual(
                    form.msg_label.get_accessible().get_role(), Atk.Role.STATUSBAR
                )
                self.assertTrue(form.msg_label.get_selectable())
                self.assertTrue(form.msg_label.get_line_wrap())
                self.assertEqual(
                    form.msg_label.get_line_wrap_mode(), Pango.WrapMode.WORD_CHAR
                )
                form.filter_id.set_text("draft <&> " + kind)
                state = form.capture_task_state()
                form.filter_id.set_text("different task")
                form.restore_task_state(state)
                self.assertEqual(form.filter_id.get_text(), "draft <&> " + kind)
        self.applied.assert_not_called()

    def test_unfinished_date_type_and_regex_are_independent(self) -> None:
        """Restoring a tab preserves unparsed dates and type/regex backing state."""
        form = self.form("Person")
        form.filter_birth.entry.set_text("between 1886 and ")
        form.etype.get_child().set_text("Fictional custom event")
        form.filter_regex.set_active(True)
        form.sensitive_regex.set_active(True)
        first = form.capture_task_state()
        form.filter_birth.entry.set_text("not yet a date")
        form.etype.get_child().set_text("Other event")
        form.filter_regex.set_active(False)
        second = form.capture_task_state()
        form.restore_task_state(first)
        self.assertEqual(form.filter_birth.entry.get_text(), "between 1886 and ")
        self.assertEqual(str(form.filter_event.get_type()), "Fictional custom event")
        self.assertTrue(form.sensitive_regex.get_active())
        self.assertTrue(form.sensitive_regex.get_sensitive())
        form.restore_task_state(second)
        self.assertEqual(form.filter_birth.entry.get_text(), "not yet a date")
        self.assertEqual(str(form.filter_event.get_type()), "Other event")
        self.assertFalse(form.sensitive_regex.get_sensitive())
        self.applied.assert_not_called()

    def test_blank_distance_keeps_unit_and_no_normalisation(self) -> None:
        """A blank unsubmitted distance must not become an applied zero."""
        form = self.form("Place")
        form.filter_within.entry.set_text("")
        form.filter_within.unit.set_active(1)
        state = form.capture_task_state()
        form.filter_within.set_value(30, 0)
        form.restore_task_state(state)
        self.assertEqual(form.filter_within.entry.get_text(), "")
        self.assertEqual(form.filter_within.unit.get_active(), 1)
        self.applied.assert_not_called()

    def test_tag_and_custom_filter_reordering_and_removal(self) -> None:
        """Semantic selections survive reordered models and safely handle deletion."""
        with DbTxn("Fictional tag", self.database) as txn:
            tag = Tag()
            tag.set_name("Zulu")
            self.database.add_tag(tag, txn)
        form = self.form("Person")
        form.tag.set_active(1)
        selected = GenericFilterFactory("Person")()
        selected.set_name("Selected filter")
        alternate = GenericFilterFactory("Person")()
        alternate.set_name("Other filter")
        model = form.generic.get_model()
        model.append([selected.get_name(), selected])
        form.generic.set_active(len(model) - 1)
        saved = form.capture_task_state()
        with DbTxn("Earlier alphabetical tag", self.database) as txn:
            earlier = Tag()
            earlier.set_name("Alpha")
            self.database.add_tag(earlier, txn)
        model.clear()
        model.append(["", None])
        model.append([alternate.get_name(), alternate])
        model.append([selected.get_name(), selected])
        form.restore_task_state(saved)
        self.assertEqual(form.tag.get_active(), 2)
        self.assertIs(model[form.generic.get_active_iter()][1], selected)
        model.remove(model.get_iter_from_string("2"))
        with DbTxn("Remove saved tag", self.database) as txn:
            self.database.remove_tag(tag.handle, txn)
        form.restore_task_state(saved)
        self.assertEqual(form.tag.get_active(), 0)
        self.assertEqual(form.generic.get_active(), 0)
        self.applied.assert_not_called()

    def test_docked_detached_and_removed_instances(self) -> None:
        """Only the same surviving Filter Gramplets receive their own snapshots."""
        docked, detached = self.form("Person"), self.form("Person")
        docked.filter_name.set_text("Docked draft")
        detached.filter_name.set_text("Detached draft")
        first = SimpleNamespace(pui=SimpleNamespace(filter=docked))
        second = SimpleNamespace(pui=SimpleNamespace(filter=detached))
        bar: Any = SimpleNamespace(
            get_children=lambda: [first], detached_gramplets=[second]
        )
        snapshot = GrampletBar.capture_filter_drafts(bar)
        docked.filter_name.set_text("Other task")
        detached.filter_name.set_text("Other detached task")
        GrampletBar.restore_filter_drafts(bar, snapshot)
        self.assertEqual(docked.filter_name.get_text(), "Docked draft")
        self.assertEqual(detached.filter_name.get_text(), "Detached draft")
        bar.detached_gramplets = []
        detached.filter_name.set_text("Removed instance")
        GrampletBar.restore_filter_drafts(bar, snapshot)
        self.assertEqual(detached.filter_name.get_text(), "Removed instance")
        self.applied.assert_not_called()


if __name__ == "__main__":
    unittest.main()
