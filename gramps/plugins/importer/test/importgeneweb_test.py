#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013 Vassilii Khachaturov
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

"""
Unit test of the GeneWebParser
"""

import logging
import unittest
from dataclasses import replace
from io import BytesIO

from ....gen.plug._importanalysis import ImportAnalysisLimits, ImportAnalysisStatus
from ..importgeneweb import GeneWebParser, analyse_import
from ....gen.lib.date import Date


class ParseDateTest(unittest.TestCase):
    def setUp(self):
        self.parse = GeneWebParser(dbase=None, file=None).parse_date

    def test_regular_date_parsed_dmy(self):
        d = self.parse("28/2/1876")
        self.assertEqual(d.get_ymd(), (1876, 2, 28))

    def test_invalid_date_stays_verbatim_text(self):
        text = "29/2/1875"
        logging.disable(logging.WARNING)
        d = self.parse(text)
        logging.disable(logging.NOTSET)
        self.assertEqual(d.get_modifier(), Date.MOD_TEXTONLY)
        self.assertEqual(d.get_text(), text)


class ImportAnalysisTest(unittest.TestCase):
    """Bound GeneWeb review to file markers without running the importer."""

    def analyze(self, content, limits=None, cancelled=lambda: False):
        """Analyze a fictional byte stream with explicit local work limits."""
        return analyse_import(
            BytesIO(content),
            limits=limits or ImportAnalysisLimits(),
            cancelled=cancelled,
        )

    def test_counts_declaration_markers_and_keeps_other_scopes_unassessed(self):
        """Counts describe only physical fam/rel markers, not saved people."""
        result = self.analyze(b"gwplus\nfam TEST\nrel person\nfam SECOND\nnotes\n")
        records = result.categories["records"]
        self.assertEqual(result.format_version, "GeneWeb+")
        self.assertEqual(records.status, ImportAnalysisStatus.COMPLETE)
        self.assertIn("fam declarations: 2", records.summary)
        self.assertIn("rel declarations: 1", records.summary)
        self.assertIn("saved record counts", records.scope)
        for key in (
            "unsupported_content",
            "duplicate_candidates",
            "media_availability",
            "privacy",
        ):
            self.assertEqual(
                result.categories[key].status, ImportAnalysisStatus.NOT_ASSESSED
            )

    def test_limits_cancellation_and_invalid_position_are_incomplete(self):
        """Partial scans never imply complete counts or destination comparison."""
        content = b"fam FIRST\nrel SECOND\n"
        limits = ImportAnalysisLimits()
        cases = (
            (replace(limits, source_bytes=1), None),
            (replace(limits, chunk_bytes=2), None),
            (replace(limits, max_elements=1), None),
            (replace(limits, max_records=1), None),
            (limits, lambda: True),
        )
        for limited, cancelled in cases:
            with self.subTest(limits=limited, cancelled=cancelled is not None):
                result = self.analyze(
                    content,
                    limits=limited,
                    cancelled=cancelled or (lambda: False),
                )
                self.assertEqual(
                    result.categories["records"].status,
                    ImportAnalysisStatus.INCOMPLETE,
                )
                self.assertTrue(result.categories["records"].reason)

        stream = BytesIO(content)
        stream.seek(1)
        result = analyse_import(stream, limits=limits, cancelled=lambda: False)
        self.assertEqual(
            result.categories["records"].status, ImportAnalysisStatus.INCOMPLETE
        )
