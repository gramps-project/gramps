#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps project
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
"""Resolve the shared CSV preferences independently of display labels."""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import csv
from _csv import Dialect

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

CUSTOM_DIALECT = "__gramps_custom__"


def normalise_csv_dialect(name: str) -> str:
    """Recognise the stable Custom key and supported legacy display labels."""
    if not isinstance(name, str) or not name:
        raise ValueError(_("Choose a CSV format in CSV Dialect settings."))
    if name in (CUSTOM_DIALECT, "Custom", _("Custom")):
        return CUSTOM_DIALECT
    return name


def csv_dialect_label(name: str) -> str:
    """Return a display label without changing the saved preference."""
    return _("Custom") if normalise_csv_dialect(name) == CUSTOM_DIALECT else name


def resolve_csv_dialect(name: str, delimiter: str) -> Dialect:
    """Validate and freeze the exact dialect before reading or opening output."""
    key = normalise_csv_dialect(name)
    try:
        if key == CUSTOM_DIALECT:
            if (
                not isinstance(delimiter, str)
                or len(delimiter) != 1
                or delimiter in ("\r", "\n", "\0")
            ):
                raise ValueError(
                    _(
                        "Choose one delimiter character in CSV Dialect settings; "
                        "line breaks and the null character cannot be delimiters."
                    )
                )
            return csv.reader((), delimiter=delimiter).dialect
        return csv.reader((), dialect=key).dialect
    except (csv.Error, TypeError) as error:
        raise ValueError(
            _(
                "CSV format '%s' is unavailable or invalid. "
                "Choose a format in CSV Dialect settings."
            )
            % name
        ) from error
