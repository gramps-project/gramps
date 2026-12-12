#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2006  Brian Matherly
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
Mime utility functions for the MS Windows platform
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import os
from winreg import HKEY_CLASSES_ROOT, ConnectRegistry, OpenKey, QueryValue, QueryValueEx

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from . import _pythonmime
from ..const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext


def get_description(mime_type: str) -> str:
    """Return the registered description or the translated fallback."""
    extension = _get_extension(mime_type)
    progid = _get_prog_id(extension)

    if progid:
        try:
            with ConnectRegistry(None, HKEY_CLASSES_ROOT) as registry:
                return QueryValue(registry, progid) or _("unknown")
        except OSError:
            pass
    return _("unknown")


def get_type(file: str) -> str:
    """Return the MIME type of the specified file."""
    return _pythonmime.get_type(file)


def mime_type_is_defined(mime_type: str) -> bool:
    """
    Return True if a description for a mime type exists.
    """
    return bool(_get_extension(mime_type)) or _pythonmime.mime_type_is_defined(
        mime_type
    )


# -------------------------------------------------------------------------
#
# private functions
#
# -------------------------------------------------------------------------
def _get_extension(mime_type: str) -> str | None:
    """
    Return the extension associated with this mime type
    Return None if no association exists
    """
    try:
        with (
            ConnectRegistry(None, HKEY_CLASSES_ROOT) as registry,
            OpenKey(registry, r"MIME\DataBase\Content Type") as section,
            OpenKey(section, mime_type) as key,
        ):
            extension, _kind = QueryValueEx(key, "Extension")
            if isinstance(extension, str) and extension:
                return extension
    except OSError:
        pass
    return {"application/abiword": ".abw", "application/rtf": ".rtf"}.get(mime_type)


def _get_prog_id(extension: str | None) -> str | None:
    """
    Return the program ID associated with this extension
    Return None if no association exists
    """
    if not extension:
        return None

    try:
        with ConnectRegistry(None, HKEY_CLASSES_ROOT) as registry:
            return QueryValue(registry, extension)
    except OSError:
        return None
