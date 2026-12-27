#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  David Straub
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""Custom filters stored in a family tree"""

# ------------------------
# Python modules
# ------------------------
import logging
import os
import re
from typing import Any
from xml.etree import ElementTree

# ------------------------
# Gramps modules
# ------------------------
from ..const import CUSTOM_FILTERS, USER_CONFIG, VERSION_DIR_NAME
from ..const import GRAMPS_LOCALE as glocale
from ..db.base import DbReadBase

# ------------------------
# Gramps specific
# ------------------------
from ._filterlist import FilterList
from ._filterparser import FilterParser, find_rule_class
from ._genericfilter import GenericFilter
from .rules import MatchesFilterBase

_ = glocale.translation.gettext

LOG = logging.getLogger(__name__)


# ------------------------------------------------------------
#
# DbFilterList
#
# ------------------------------------------------------------
class DbFilterList(FilterList):
    """
    The custom filters of a family tree.

    Each filter is stored in the database as a dictionary::

        {
            "namespace": "Person",
            "name": "Ancestors",
            "comment": "",
            "function": "and",
            "invert": False,
            "rules": [
                {
                    "class": "IsAncestorOf",
                    "args": ["I0044", "1"],
                    "use_regex": False,
                    "use_case": False,
                }
            ],
        }
    """

    def __init__(self, db: DbReadBase) -> None:
        """
        Create an empty list. Call :meth:`load` to read the filters.

        :param db: The database that stores the filters. For a proxy, this is
            the database behind it.
        :type db: DbReadBase
        """
        super().__init__("")
        self.db = getattr(db, "basedb", None) or db
        # Stored filters using rules which are not available, for example
        # because an addon is not installed, and filters depending on them.
        # Loading them without those rules would change what they match, so
        # they are only kept for saving.
        self._unavailable: list[dict[str, Any]] = []

    def load(self) -> None:
        """
        Read the filters from the database.
        """
        if not self.db.is_open():
            return
        available = []
        for data in self.db.get_custom_filters() or []:
            missing = [
                rule["class"]
                for rule in data["rules"]
                if find_rule_class(rule["class"], data["namespace"]) is None
            ]
            if missing:
                LOG.warning(
                    "Custom filter '%s' is not available, unknown rules: %s",
                    data["name"],
                    ", ".join(missing),
                )
                self._unavailable.append(data)
            else:
                available.append(data)

        # Each pass hides at least one more filter or is the last one, so this
        # ends even if filters depend on each other.
        while True:
            hidden = {(data["namespace"], data["name"]) for data in self._unavailable}
            dependents = [data for data in available if self._references(data) & hidden]
            if not dependents:
                break
            for data in dependents:
                LOG.warning(
                    "Custom filter '%s' is not available, as it depends on "
                    "another filter which is not",
                    data["name"],
                )
            self._unavailable += dependents
            available = [data for data in available if data not in dependents]

        parser = FilterParser(self)
        for data in available:
            self._parse_filter(parser, data)

    @staticmethod
    def _references(data: dict[str, Any]) -> set[tuple[str, str]]:
        """
        Return the filters that a stored filter depends on.

        :param data: The stored filter. All of its rules must be available.
        :type data: dict[str, Any]
        :returns: The namespaces and names of the filters.
        :rtype: set[tuple[str, str]]
        """
        result: set[tuple[str, str]] = set()
        for rule in data["rules"]:
            rule_class = find_rule_class(rule["class"], data["namespace"])
            if rule_class is None:
                continue
            if issubclass(rule_class, MatchesFilterBase):
                # The filter may be of another namespace than the rule
                namespace = rule_class.namespace or data["namespace"]
                result.update((namespace, name) for name in rule["args"][:1])
            else:
                result.update(
                    (data["namespace"], arg)
                    for label, arg in zip(rule_class.labels, rule["args"])
                    if label == _("Filter name:")
                )
        return result

    @staticmethod
    def _parse_filter(parser: FilterParser, data: dict[str, Any]) -> None:
        """
        Pass a stored filter to the XML parser, which upgrades old rules.

        :param parser: The parser, which adds the filter to its filter list.
        :type parser: FilterParser
        :param data: The stored filter.
        :type data: dict[str, Any]
        """
        attrs = {key: data[key] for key in ("name", "function", "comment")}
        if data["invert"]:
            attrs["invert"] = "1"
        parser.startElement("object", {"type": data["namespace"]})
        parser.startElement("filter", attrs)
        for rule in data["rules"]:
            parser.startElement(
                "rule",
                {
                    "class": rule["class"],
                    "use_regex": str(rule["use_regex"]),
                    "use_case": str(rule["use_case"]),
                },
            )
            for arg in rule["args"]:
                parser.startElement("arg", {"value": arg})
            parser.endElement("rule")

    def save(self) -> None:
        """
        Write the filters to the database.
        """
        if not self.db.is_open():
            LOG.warning("Custom filters not saved, the database is closed")
            return
        stored = [
            self._filter_to_data(namespace, filt)
            for namespace, filters in self.filter_namespaces.items()
            for filt in sorted(
                filters, key=lambda filt: glocale.sort_key(filt.get_name())
            )
        ]
        names = {(data["namespace"], data["name"]) for data in stored}
        self._unavailable = [
            data
            for data in self._unavailable
            if (data["namespace"], data["name"]) not in names
        ]
        self.db.set_custom_filters(stored + self._unavailable)

    @staticmethod
    def _filter_to_data(namespace: str, filt: GenericFilter) -> dict[str, Any]:
        """
        Convert a filter to the format stored in the database.

        :param namespace: The namespace of the filter.
        :type namespace: str
        :param filt: The filter to convert.
        :type filt: GenericFilter
        :returns: The filter as a dictionary.
        :rtype: dict[str, Any]
        """
        return {
            "namespace": namespace,
            "name": filt.get_name(),
            "comment": filt.get_comment(),
            "function": filt.get_logical_op(),
            "invert": bool(filt.get_invert()),
            "rules": [
                {
                    "class": rule.__class__.__name__,
                    "args": [str(value) for value in rule.values()],
                    "use_regex": bool(rule.use_regex),
                    "use_case": bool(rule.use_case),
                }
                for rule in filt.get_rules()
            ],
        }


def find_legacy_filters() -> str | None:
    """
    Find the XML file in which older versions stored the custom filters.

    Each version has its own configuration directory and the file was never
    copied to that of a new version, so fall back to the most recent one.

    :returns: The path of the file, or ``None`` if there is none.
    :rtype: str | None
    """
    if os.path.isfile(CUSTOM_FILTERS):
        return CUSTOM_FILTERS
    if not os.path.isdir(USER_CONFIG):
        return None
    current = int(VERSION_DIR_NAME.removeprefix("gramps"))
    versions = [
        int(match.group(1))
        for match in (
            re.fullmatch(r"gramps(\d+)", name) for name in os.listdir(USER_CONFIG)
        )
        if match
    ]
    for version in sorted(versions, reverse=True):
        path = os.path.join(
            USER_CONFIG, f"gramps{version}", os.path.basename(CUSTOM_FILTERS)
        )
        if version < current and os.path.isfile(path):
            return path
    return None


def read_legacy_filters(path: str) -> list[dict[str, Any]]:
    """
    Convert an XML file of custom filters to the format stored in the database.

    Rules are not checked, as they may be provided by an addon which is yet to
    be installed.

    :param path: The path of the XML file.
    :type path: str
    :returns: The filters.
    :rtype: list[dict[str, Any]]
    """
    result = []
    for obj in ElementTree.parse(path).getroot().iter("object"):
        namespace = obj.get("type", "generic")
        if namespace == "MediaObject":
            namespace = "Media"
        for filt in obj.iter("filter"):
            result.append(
                {
                    "namespace": namespace,
                    "name": filt.attrib["name"],
                    "comment": filt.get("comment", ""),
                    "function": filt.get("function", "and"),
                    "invert": bool(filt.get("invert")),
                    "rules": [
                        {
                            "class": rule.attrib["class"],
                            "args": [arg.attrib["value"] for arg in rule.iter("arg")],
                            "use_regex": rule.get("use_regex") == "True",
                            "use_case": rule.get("use_case") == "True",
                        }
                        for rule in filt.iter("rule")
                    ],
                }
            )
    return result


def import_legacy_filters(db: DbReadBase) -> None:
    """
    Copy the custom filters of older versions to a family tree.

    This does nothing if custom filters were already stored in the tree. The
    XML file is kept, as other trees may still need it.

    :param db: The database to copy the filters to.
    :type db: DbReadBase
    """
    if db.get_custom_filters() is not None:
        return
    path = find_legacy_filters()
    if path is None:
        return
    try:
        custom_filters = read_legacy_filters(path)
    except (OSError, ElementTree.ParseError, KeyError) as err:
        LOG.warning("Could not import custom filters from %s: %s", path, err)
        return
    LOG.info("Importing %d custom filters from %s", len(custom_filters), path)
    db.set_custom_filters(custom_filters)
