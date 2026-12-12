#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2007  Donald N. Allingham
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

"""Container class for managing the generic filters"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from io import StringIO
import os
import hashlib
import logging
import tempfile
from copy import deepcopy
from collections import abc
from typing import TextIO

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ._filterparser import FilterParser
from ._genericfilter import GenericFilter, GenericFilterFactory
from .rules import Rule
from ..plug import BasePluginManager
from ..const import GRAMPS_LOCALE as glocale
from ..utils.file import settings_parser

PLUGMAN = BasePluginManager.get_instance()
LOG = logging.getLogger(__name__)
_ = glocale.translation.gettext


# -------------------------------------------------------------------------
#
# FilterList
#
# -------------------------------------------------------------------------
class FilterList:
    """
    Container class for managing the generic filters.
    It stores, saves, and loads the filters.
    """

    def __init__(self, file):
        self.filter_namespaces = {}
        self.file = os.path.expanduser(file)
        self._cached = {}
        self.load_error = None
        self._baseline = self._file_digest()
        self.dirty = False
        self.pending_renames: list[tuple[str, str, str]] = []

    def _file_digest(self) -> bytes | None:
        """Capture the exact shared library without retaining its private text."""
        try:
            with open(self.file, "rb") as source:
                return hashlib.sha256(source.read()).digest()
        except FileNotFoundError:
            return None
        except OSError:
            return b"unreadable"

    @staticmethod
    def detached_filter(namespace: str, source: GenericFilter) -> GenericFilter:
        """Copy definition parameters and rule classes without preparation state."""
        result = GenericFilterFactory(namespace)(source)
        result.set_rules(
            [
                rule.__class__(
                    deepcopy(list(rule.values())), rule.use_regex, rule.use_case
                )
                for rule in source.get_rules()
            ]
        )
        return result

    def references(
        self, namespace: str, name: str
    ) -> list[tuple[str, GenericFilter, Rule, int]]:
        """Find exact filter arguments, including cross-namespace dependencies."""
        return [
            (space, filt, rule, slot)
            for space, filters in self.filter_namespaces.items()
            for filt in filters
            for rule in filt.get_rules()
            for target, slot in rule.filter_references()
            if target == namespace
            and 0 <= slot < len(rule.values())
            and rule.values()[slot] == name
        ]

    def rename_references(self, namespace: str, old_name: str, new_name: str) -> None:
        """Rename only the referenced definition argument, not arbitrary values."""
        if not old_name or old_name == new_name:
            return
        for _space, _filt, rule, slot in self.references(namespace, old_name):
            values = list(rule.values())
            values[slot] = new_name
            rule.set_list(values)
        self._cached.clear()
        self.dirty = True
        self.pending_renames.append((namespace, old_name, new_name))

    def dependent_filters(
        self, namespace: str, filt: GenericFilter
    ) -> list[tuple[str, GenericFilter]]:
        """Collect transitive dependants once, even through dependency cycles."""
        pending = [(namespace, filt)]
        result = []
        seen = set()
        while pending:
            space, current = pending.pop()
            key = (space, id(current))
            if key in seen:
                continue
            seen.add(key)
            result.append((space, current))
            pending.extend(
                (owner_space, owner)
                for owner_space, owner, _rule, _slot in self.references(
                    space, current.get_name()
                )
            )
        return result

    def get_filters_dict(self, namespace="generic"):
        """
        This runs every for every item to be matched!
        """
        if self._cached.get(namespace, None) is None:
            filters = self.get_filters(namespace)
            self._cached[namespace] = dict([(filt.name, filt) for filt in filters])
        return self._cached[namespace]

    def get_filters(self, namespace="generic"):
        """
        This runs every for every item to be matched!
        """
        if namespace in self.filter_namespaces:
            filters = list(self.filter_namespaces[namespace])
        else:
            filters = []
        plugins = PLUGMAN.process_plugin_data("Filters")
        if plugins:
            plugin_filters = []
            try:
                for plug in plugins:
                    if isinstance(plug, abc.Callable):
                        plug = plug(namespace)
                    if plug:
                        if isinstance(plug, (list, tuple)):
                            for subplug in plug:
                                plugin_filters.append(subplug)
                        else:
                            plugin_filters.append(plug)
            except:
                import traceback

                traceback.print_exc()
            filters += plugin_filters
        return filters

    def add(self, namespace, filt):
        """add a custom filter"""
        assert isinstance(namespace, str)

        if namespace not in self.filter_namespaces:
            self.filter_namespaces[namespace] = []
        self.filter_namespaces[namespace].append(filt)
        self._cached.clear()
        self.dirty = True

    def load(self):
        """load a custom filter"""
        self.load_error = None
        try:
            if os.path.isfile(self.file):
                parser = settings_parser()
                staged = FilterList(self.file)
                content = FilterParser(staged)
                parser.setContentHandler(content)
                with open(self.file, "rb") as the_file:
                    payload = the_file.read()
                baseline = hashlib.sha256(payload).digest()
                parser.parse(StringIO(payload.decode("utf8")))
                if content.errors:
                    raise ValueError(
                        _(
                            "Some filter rules or their arguments could not be loaded. Restore the required add-ons or repair their definitions before saving this library."
                        )
                    )
                if baseline != self._file_digest():
                    raise OSError(
                        _(
                            "The filter library changed while it was being read. Open it again."
                        )
                    )
                self.filter_namespaces = staged.filter_namespaces
                self._baseline = baseline
            else:
                self.filter_namespaces = {}
                self._baseline = None
            self._cached.clear()
            self.dirty = False
            self.pending_renames.clear()
        except Exception as error:
            self.load_error = error
            LOG.warning("Could not load the complete custom-filter library")

    def loadString(self, string):
        """load a custom filter from the provided string"""
        self.load_error = None
        try:
            staged = FilterList(self.file)
            parser = settings_parser()
            content = FilterParser(staged)
            parser.setContentHandler(content)
            parser.parse(StringIO(string))
            if content.errors:
                raise ValueError(_("Some filter rules could not be loaded."))
            self.filter_namespaces = staged.filter_namespaces
            self._cached.clear()
            self.dirty = True
        except Exception as error:
            self.load_error = error
            LOG.warning("Could not parse the complete custom-filter definition")

    def fix(self, line: str, strip: bool = True) -> str:
        """sanitize the custom filter name, if needed"""
        new_line = str(line).strip() if strip else str(line)
        if any(ord(char) < 32 and char not in "\t\n\r" for char in new_line):
            raise ValueError(
                _(
                    "A filter value contains a control character that cannot be saved in XML."
                )
            )
        new_line = new_line.replace("&", "&amp;")
        new_line = new_line.replace(">", "&gt;")
        new_line = new_line.replace("<", "&lt;")
        return (
            new_line.replace('"', "&quot;")
            .replace("\t", "&#9;")
            .replace("\n", "&#10;")
            .replace("\r", "&#13;")
        )

    def save(self):
        """save the list of custom filters"""
        if self.load_error is not None:
            raise OSError(
                _(
                    "The filter library was not fully loaded. Its existing file has been preserved."
                )
            ) from self.load_error
        if self._baseline == b"unreadable":
            raise OSError(
                _(
                    "The existing filter library could not be read. It has not been overwritten."
                )
            )
        if self._file_digest() != self._baseline:
            raise OSError(
                _(
                    "Another window changed the filter library. Your drafts are retained; the newer file has not been overwritten."
                )
            )
        directory = os.path.dirname(os.path.abspath(self.file))
        descriptor, temporary = tempfile.mkstemp(
            prefix=".filters-", suffix=".xml", dir=directory
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf8") as file:
                self._write(file)
                file.flush()
                os.fsync(file.fileno())
            if self._file_digest() != self._baseline:
                raise OSError(
                    _(
                        "The filter library changed before saving. Your drafts are retained."
                    )
                )
            os.replace(temporary, self.file)
            self._baseline = self._file_digest()
            self.dirty = False
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def save_copy(self, destination: str) -> None:
        """Persist complete retained drafts separately from the shared library."""
        if self.load_error is not None:
            raise OSError(
                _("An incomplete filter library cannot be saved as a draft copy.")
            )
        if os.path.normcase(os.path.abspath(destination)) == os.path.normcase(
            os.path.abspath(self.file)
        ):
            raise OSError(_("Choose a separate file for the draft copy."))
        copy = FilterList(destination)
        copy.filter_namespaces = self.filter_namespaces
        copy.save()

    def _write(self, file: TextIO) -> None:
        """Write the existing XML representation to a detached destination."""
        file.write('<?xml version="1.0" encoding="utf-8"?>\n')
        file.write("<filters>\n")
        for namespace, definitions in self.filter_namespaces.items():
            file.write('  <object type="%s">\n' % self.fix(namespace))
            for the_filter in sorted(
                definitions, key=lambda item: glocale.sort_key(item.get_name())
            ):
                file.write('    <filter name="%s"' % self.fix(the_filter.get_name()))
                file.write(' function="%s"' % self.fix(the_filter.get_logical_op()))
                if the_filter.invert:
                    file.write(' invert="1"')
                comment = the_filter.get_comment()
                if comment:
                    file.write(' comment="%s"' % self.fix(comment))
                file.write(">\n")
                for rule in the_filter.get_rules():
                    file.write(
                        '      <rule class="%s" use_regex="%s" use_case="%s">\n'
                        % (rule.__class__.__name__, rule.use_regex, rule.use_case)
                    )
                    for value in rule.values():
                        file.write(
                            '        <arg value="%s"/>\n' % self.fix(value, strip=False)
                        )
                    file.write("      </rule>\n")
                file.write("    </filter>\n")
            file.write("  </object>\n")
        file.write("</filters>\n")
