#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2008       Brian G. Matherly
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
This module provides the :class:`.Plugin` class for import plugins.
"""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from . import Plugin
from ._importanalysis import ImportAnalyzer


class ImportPlugin(Plugin):
    """
    This class represents a plugin for importing data into Gramps
    """

    def __init__(
        self,
        name: str,
        description: str,
        import_function: Callable[..., Any],
        extension: str,
        import_analyser: ImportAnalyzer | None = None,
        analysis_unavailable_reason: str | None = None,
    ) -> None:
        """
        :param name: A friendly name to call this plugin.
            Example: "GEDCOM Import"
        :type name: string
        :param description: A short description of the plugin.
            Example: "This plugin will import a GEDCOM file into a database"
        :type description: string
        :param import_function: A function to call to perform the import.
            The function must take the form:
                def import_function(db, filename, user):
            where:
                "db" is a Gramps database to import the data into
                "filename" is the file that contains data to be imported
                "user" is an instance of the User class implementing
                       GUI functions (callbacks, errors, warnings, etc)
        :type import_function: callable
        :param extension: The extension for the files imported by this plugin.
            Example: "ged"
        :type extension: str
        :param import_analyser: Optional read-only analyzer for import review.
        :type import_analyser: ImportAnalyzer or None
        :param analysis_unavailable_reason: Optional importer-specific explanation
            when no read-only analyzer is available.
        :type analysis_unavailable_reason: str or None
        :return: nothing
        """
        Plugin.__init__(self, name, description, import_function.__module__)
        self.__import_func = import_function
        self.__import_analyser = import_analyser
        self.__analysis_unavailable_reason = analysis_unavailable_reason
        self.__extension = extension

    def get_import_function(self) -> Callable[..., Any]:
        """
        Get the import function for this plugins.

        :return: the callable import_function passed into :meth:`__init__`
        """
        return self.__import_func

    def get_import_analyser(self) -> ImportAnalyzer | None:
        """Return the optional read-only analyzer for this selected importer."""
        return self.__import_analyser

    def get_analysis_unavailable_reason(self) -> str | None:
        """Return why this importer cannot provide a read-only assessment."""
        return self.__analysis_unavailable_reason

    def get_extension(self) -> str:
        """
        Get the extension for the files imported by this plugin.

        :return: str
        """
        return self.__extension
