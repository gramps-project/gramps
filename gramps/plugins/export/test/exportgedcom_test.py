#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps contributors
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

"""Tests for GEDCOM export."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import unittest
from unittest.mock import Mock

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.errors import HandleError
from gramps.plugins.export.exportgedcom import GedcomWriter


class GedcomWriterTest(unittest.TestCase):
    """Test GEDCOM writer handling of invalid references."""

    def test_missing_citation_handle_is_skipped(self):
        """Skip a stale citation handle rather than failing the export."""
        writer = GedcomWriter.__new__(GedcomWriter)
        writer.dbase = Mock()
        writer.dbase.get_citation_from_handle.side_effect = HandleError(
            "Handle missing not found"
        )

        writer._source_ref_record(2, "missing")

        writer.dbase.get_citation_from_handle.assert_called_once_with("missing")
        writer.dbase.get_source_from_handle.assert_not_called()


if __name__ == "__main__":
    unittest.main()
