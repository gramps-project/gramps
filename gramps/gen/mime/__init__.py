#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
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
# gen/mime/__init__.py

from collections.abc import Callable

get_type: Callable[[str], str]
try:
    from ._winmime import (
        get_description as get_description,
        get_type as _windows_type,
        mime_type_is_defined as mime_type_is_defined,
    )

    get_type = _windows_type
except ImportError:
    from ._pythonmime import (
        get_description as get_description,
        get_type as _portable_type,
        mime_type_is_defined as mime_type_is_defined,
    )

    get_type = _portable_type


def base_type(val: str) -> str:
    """Return the MIME family without its subtype."""
    return val.partition("/")[0]


def is_image_type(val: str) -> bool:
    """Identify image media by family."""
    return base_type(val) == "image"


def is_directory(val: str) -> bool:
    """Identify directory entries rather than media files."""
    return base_type(val) == "x-directory"


_invalid_mime_types = ("x-directory", "x-special")


def is_valid_type(val: str) -> bool:
    """Exclude directory and special device entries."""
    return base_type(val) not in _invalid_mime_types
