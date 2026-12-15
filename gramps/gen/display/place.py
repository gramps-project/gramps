#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2014-2017  Nick Hall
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
Class handling displaying of places.
"""

# ---------------------------------------------------------------
#
# Python imports
#
# ---------------------------------------------------------------
from __future__ import annotations

import os
import logging
import tempfile
import xml.dom.minidom
from typing import TYPE_CHECKING

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..const import PLACE_FORMATS, GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from ..config import config
from ..utils.location import get_location_list
from ..utils.file import read_data_tree
from ..lib import PlaceType
from ..errors import ValidationError

if TYPE_CHECKING:
    from ..db import DbReadBase
    from ..lib import Date, Event, Place
    from ..proxy.cache import CacheProxyDb

LOG = logging.getLogger(__name__)
_UNGUARDED_FORMAT_FILE = object()


# -------------------------------------------------------------------------
#
# PlaceFormat class
#
# -------------------------------------------------------------------------
class PlaceFormat:
    def __init__(self, name, levels, language, street, reverse):
        self.name = name
        self.levels = levels
        self.language = language
        self.street = street
        self.reverse = reverse


# -------------------------------------------------------------------------
#
# PlaceDisplay class
#
# -------------------------------------------------------------------------
class PlaceDisplay:
    def __init__(self):
        self.place_formats = []
        self.default_format = config.get("preferences.place-format")
        if os.path.exists(PLACE_FORMATS):
            try:
                self.load_formats()
                return
            except Exception:
                LOG.exception("Unable to load Place formats")
        pf = PlaceFormat(_("Full"), ":", "", 0, False)
        self.place_formats.append(pf)

    def display_event(
        self, db: DbReadBase | CacheProxyDb, event: Event | None, fmt: int = -1
    ) -> str:
        """Format the event's recorded place at the event date, if available."""
        if not event:
            return ""
        place_handle = event.get_place_handle()
        if place_handle:
            place = db.get_place_from_handle(place_handle)
            return self.display(db, place, event.get_date_object(), fmt)
        else:
            return ""

    def display(
        self,
        db: DbReadBase | CacheProxyDb,
        place: Place | None,
        date: Date | None = None,
        fmt: int = -1,
    ) -> str:
        """Format the visible place hierarchy for a date and display format."""
        if not place:
            return ""
        if not config.get("preferences.place-auto"):
            return place.title
        else:
            if fmt == -1:
                fmt = config.get("preferences.place-format")
            if not 0 <= fmt < len(self.place_formats):
                fmt = 0
            pf = self.place_formats[fmt]
            lang = pf.language
            all_places = get_location_list(db, place, date, lang)

            # Apply format string to place list
            index = _find_populated_place(all_places)
            places = []
            for slice in pf.levels.split(","):
                parts = slice.split(":")
                if len(parts) == 1:
                    offset = _get_offset(parts[0], index)
                    if offset is not None:
                        try:
                            places.append(all_places[offset])
                        except IndexError:
                            pass
                elif len(parts) == 2:
                    start = _get_offset(parts[0], index)
                    end = _get_offset(parts[1], index)
                    if start is None:
                        places.extend(all_places[:end])
                    elif end is None:
                        places.extend(all_places[start:])
                    else:
                        places.extend(all_places[start:end])

            if pf.street:
                types = [item[1] for item in places]
                try:
                    idx = types.index(PlaceType.NUMBER)
                except ValueError:
                    idx = None
                if idx is not None and len(places) > idx + 1:
                    if pf.street == 1:
                        combined = (
                            places[idx][0] + " " + places[idx + 1][0],
                            places[idx + 1][1],
                        )
                    else:
                        combined = (
                            places[idx + 1][0] + " " + places[idx][0],
                            places[idx + 1][1],
                        )
                    places = places[:idx] + [combined] + places[idx + 2 :]

            names = [item[0] for item in places]
            if pf.reverse:
                names.reverse()

            # TODO for Arabic, should the next line's comma be translated?
            return ", ".join(names)

    def get_formats(self):
        return self.place_formats

    def set_formats(self, formats):
        self.place_formats = formats

    def load_formats(self) -> None:
        """Publish a complete XML catalogue after every format has been read."""
        catalogue = read_data_tree(PLACE_FORMATS).getroot()
        if catalogue is None or catalogue.tag != "place_formats":
            raise ValidationError(_("Place format catalogue is missing."))
        formats = []
        for fmt in catalogue.iter("format"):
            values = fmt.attrib
            formats.append(
                PlaceFormat(
                    values["name"],
                    values["levels"],
                    values["language"],
                    int(values["street"]),
                    values["reverse"] == "True",
                )
            )
        if not formats:
            raise ValidationError(_("Place format catalogue is empty."))
        self.set_formats(formats)

    @staticmethod
    def get_format_file_state() -> bytes | None:
        """Read the exact saved file, distinguishing absence from read failure."""
        try:
            with open(PLACE_FORMATS, "rb") as stream:
                return stream.read()
        except FileNotFoundError:
            return None

    def save_formats(
        self,
        formats: list[PlaceFormat] | None = None,
        *,
        expected: object = _UNGUARDED_FORMAT_FILE,
    ) -> None:
        """Atomically persist live or detached formats without publishing a draft."""
        if (
            expected is not _UNGUARDED_FORMAT_FILE
            and self.get_format_file_state() != expected
        ):
            raise ValidationError(
                _(
                    "Saved Place formats changed. Reopen the editor before replacing them."
                )
            )
        doc = xml.dom.minidom.Document()
        place_formats = doc.createElement("place_formats")
        doc.appendChild(place_formats)
        catalogue = self.place_formats if formats is None else formats
        for fmt in catalogue:
            node = doc.createElement("format")
            place_formats.appendChild(node)
            node.setAttribute("name", fmt.name)
            node.setAttribute("levels", fmt.levels)
            node.setAttribute("language", fmt.language)
            node.setAttribute("street", str(fmt.street))
            node.setAttribute("reverse", str(fmt.reverse))
        temporary = None
        try:
            descriptor, temporary = tempfile.mkstemp(
                prefix=".place-formats-",
                suffix=".xml",
                dir=os.path.dirname(PLACE_FORMATS) or ".",
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                doc.writexml(stream, addindent="  ", newl="\n", encoding="utf-8")
                stream.flush()
                os.fsync(stream.fileno())
            if (
                expected is not _UNGUARDED_FORMAT_FILE
                and self.get_format_file_state() != expected
            ):
                raise ValidationError(
                    _(
                        "Saved Place formats changed. Reopen the editor before replacing them."
                    )
                )
            os.replace(temporary, PLACE_FORMATS)
            temporary = None
        finally:
            doc.unlink()
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    LOG.warning("Unable to remove temporary Place format file")


def _get_offset(value, index):
    if index is not None and value.startswith("p"):
        try:
            offset = int(value[1:])
        except ValueError:
            offset = 0
        offset += index
    else:
        try:
            offset = int(value)
        except ValueError:
            offset = None
    return offset


def _find_populated_place(places):
    populated_place = None
    for index, item in enumerate(places):
        if int(item[1]) in [
            PlaceType.HAMLET,
            PlaceType.VILLAGE,
            PlaceType.TOWN,
            PlaceType.CITY,
        ]:
            populated_place = index
    return populated_place


displayer = PlaceDisplay()
