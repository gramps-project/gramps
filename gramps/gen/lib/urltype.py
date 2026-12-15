#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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
URL types
"""

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..const import GRAMPS_LOCALE as glocale
from .grampstype import GrampsType, GrampsTypeValue

_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# UrlType
#
# -------------------------------------------------------------------------
class UrlType(GrampsType):
    """
    Class encapsulating the type of a url.
    """

    UNKNOWN = -1
    CUSTOM = 0
    EMAIL = 1
    WEB_HOME = 2
    WEB_SEARCH = 3
    WEB_FTP = 4

    _CUSTOM = CUSTOM
    _DEFAULT = UNKNOWN

    _DATAMAP = [
        (UNKNOWN, _("Unknown"), "Unknown"),
        (CUSTOM, _("Custom"), "Custom"),
        (EMAIL, _("E-mail"), "E-mail"),
        (WEB_HOME, _("Web Home"), "Web Home"),
        (WEB_SEARCH, _("Web Search"), "Web Search"),
        (WEB_FTP, _("FTP"), "FTP"),
    ]

    def __init__(self, value: GrampsTypeValue = None) -> None:
        """Initialise the native or custom link type."""
        GrampsType.__init__(self, value)
