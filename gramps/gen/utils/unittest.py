#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2022 Nick Hall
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
Utilities used in unit tests.
"""

import os
from unittest import TestCase

# -------------------------------------------------------------------------
#
# Gramps classes
#
# -------------------------------------------------------------------------
from ..const import TEST_DIR
from ..db.generic import DbGeneric
from ..db.utils import import_as_dict
from ..user import User
from ..utils.grampslocale import GrampsLocale

# -------------------------------------------------------------------------
#
# Unit test utilities
#
# -------------------------------------------------------------------------

parser = GrampsLocale(lang="en").date_parser
displayer = GrampsLocale().date_displayer


def load_example_tree(owner: type[TestCase]) -> DbGeneric:
    """Open a separate fixture with the example IDs and register cleanup first."""
    database = import_as_dict(
        os.path.join(TEST_DIR, "example.gramps"),
        User(),
        person_prefix="I%04d",
        media_prefix="O%04d",
        family_prefix="F%04d",
        source_prefix="S%04d",
        citation_prefix="C%04d",
        place_prefix="P%04d",
        event_prefix="E%04d",
        repository_prefix="R%04d",
        note_prefix="N%04d",
    )
    if database is None:
        raise AssertionError("Failed to import example database")
    owner.addClassCleanup(database.close)
    return database


def localize_date(date_str: str) -> str:
    """
    Translate a date into the current locale.
    """
    date = parser.parse(date_str)
    label = displayer.display(date)
    if not isinstance(label, str):
        raise AssertionError("Expected a localised date string")
    return label
