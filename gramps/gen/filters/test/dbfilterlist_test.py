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

"""Tests for the custom filters stored in a family tree"""

# ------------------------
# Python modules
# ------------------------
import os
import tempfile
import unittest
from typing import Any
from unittest.mock import patch

# ------------------------
# Gramps modules
# ------------------------
from gramps.cli.grampscli import CLIManager
from gramps.cli.user import User
from gramps.gen import filters
from gramps.gen.db import DBMODE_R
from gramps.gen.db.dummydb import DummyDb
from gramps.gen.db.generic import DbGeneric
from gramps.gen.db.utils import make_database
from gramps.gen.dbstate import DbState
from gramps.gen.filters import (
    DbFilterList,
    FilterList,
    GenericFilterFactory,
    _dbfilterlist,
    import_legacy_filters,
    rules,
    set_custom_filters,
)
from gramps.gen.proxy import PrivateProxyDb

LEGACY_XML = """<?xml version="1.0" encoding="utf-8"?>
<filters>
  <object type="Person">
    <filter name="A &amp; B" function="or" invert="1" comment="My comment">
      <rule class="RegExpIdOf" use_regex="True" use_case="False">
        <arg value="^I0001$"/>
      </rule>
      <rule class="AddonRule" use_regex="False" use_case="False">
        <arg value="x"/>
      </rule>
    </filter>
  </object>
  <object type="MediaObject">
    <filter name="Old" function="0">
      <rule class="AllMedia"></rule>
    </filter>
  </object>
</filters>
"""


def make_data(name: str, rule_class: str = "Everyone", *args: str) -> dict[str, Any]:
    """
    Return a stored person filter with a single rule.

    :param name: The name of the filter.
    :type name: str
    :param rule_class: The class name of the rule.
    :type rule_class: str
    :param args: The arguments of the rule.
    :type args: str
    :returns: The filter in the format stored in the database.
    :rtype: dict[str, Any]
    """
    return {
        "namespace": "Person",
        "name": name,
        "comment": "",
        "function": "and",
        "invert": False,
        "rules": [
            {
                "class": rule_class,
                "args": list(args),
                "use_regex": False,
                "use_case": False,
            }
        ],
    }


# ------------------------------------------------------------
#
# DbFilterListTestCase
#
# ------------------------------------------------------------
class DbFilterListTestCase(unittest.TestCase):
    """
    Base class providing a family tree and a configuration directory.
    """

    def setUp(self) -> None:
        """
        Create an empty family tree and configuration directory.
        """
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.config_dir = os.path.join(temp_dir.name, "config")
        self.tree_dir = self.make_dir(temp_dir.name, "tree")
        self.other_tree_dir = self.make_dir(temp_dir.name, "other")
        for name, value in (
            ("USER_CONFIG", self.config_dir),
            ("VERSION_DIR_NAME", "gramps62"),
            (
                "CUSTOM_FILTERS",
                os.path.join(self.config_dir, "gramps62", "custom_filters.xml"),
            ),
        ):
            patcher = patch.object(_dbfilterlist, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(set_custom_filters, FilterList(""))
        self.db = self.open_db(self.tree_dir)

    def make_dir(self, *parts: str) -> str:
        """
        Create a directory.

        :param parts: The components of the path.
        :type parts: str
        :returns: The path.
        :rtype: str
        """
        path = os.path.join(*parts)
        os.makedirs(path)
        return path

    def open_db(self, path: str, mode: str = "w") -> DbGeneric:
        """
        Open a family tree, creating it if needed.

        :param path: The directory of the tree.
        :type path: str
        :param mode: The mode to open the tree in.
        :type mode: str
        :returns: The open database.
        :rtype: DbGeneric
        """
        with open(os.path.join(path, "database.txt"), "w", encoding="utf8") as file:
            file.write("sqlite")
        db = make_database("sqlite")
        db.load(path, mode=mode)
        self.addCleanup(lambda: db.is_open() and db.close())
        return db

    def write_xml(self, version_dir: str, xml: str = LEGACY_XML) -> None:
        """
        Write a file of custom filters as done by older versions.

        :param version_dir: The name of the configuration directory.
        :type version_dir: str
        :param xml: The content of the file.
        :type xml: str
        """
        path = self.make_dir(self.config_dir, version_dir)
        with open(
            os.path.join(path, "custom_filters.xml"), "w", encoding="utf8"
        ) as file:
            file.write(xml)

    def stored(self) -> list[dict[str, Any]]:
        """
        Return the filters stored in the family tree, which must exist.

        :returns: The stored filters.
        :rtype: list[dict[str, Any]]
        """
        custom_filters = self.db.get_custom_filters()
        assert custom_filters is not None
        return custom_filters

    def load(self, db: Any = None) -> DbFilterList:
        """
        Load the custom filters of a family tree.

        :param db: The database, by default the one of the test.
        :type db: Any
        :returns: The custom filters.
        :rtype: DbFilterList
        """
        filter_list = DbFilterList(db or self.db)
        filter_list.load()
        return filter_list


# ------------------------------------------------------------
#
# StoreTest
#
# ------------------------------------------------------------
class StoreTest(DbFilterListTestCase):
    """
    Test loading and saving custom filters.
    """

    def test_round_trip_after_reopening(self) -> None:
        """
        All properties of a filter are kept when the tree is reopened.
        """
        filt = GenericFilterFactory("Person")()
        filt.set_name('Smith & "Söhne" <1>')
        filt.set_comment("A comment")
        filt.set_logical_op("one")
        filt.set_invert(True)
        rule = rules.person.RegExpIdOf(["^I00.*$"], use_regex=True, use_case=True)
        filt.add_rule(rule)
        filter_list = self.load()
        filter_list.add("Person", filt)
        filter_list.save()
        self.db.close()

        (loaded,) = self.load(self.open_db(self.tree_dir)).get_filters("Person")
        self.assertEqual(loaded.get_name(), 'Smith & "Söhne" <1>')
        self.assertEqual(loaded.get_comment(), "A comment")
        self.assertEqual(loaded.get_logical_op(), "one")
        self.assertTrue(loaded.get_invert())
        (loaded_rule,) = loaded.get_rules()
        self.assertIsInstance(loaded_rule, rules.person.RegExpIdOf)
        self.assertEqual(loaded_rule.values(), ["^I00.*$"])
        self.assertTrue(loaded_rule.use_regex)
        self.assertTrue(loaded_rule.use_case)

    def test_unknown_rule_is_kept(self) -> None:
        """
        A filter with an unknown rule is not offered, but survives saving.
        """
        unknown = make_data("Addon", "AddonRule", "x")
        self.db.set_custom_filters([unknown, make_data("All")])
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            filter_list = self.load()
        self.assertEqual(list(filter_list.get_filters_dict("Person")), ["All"])
        filter_list.save()
        self.assertIn(unknown, self.stored())

    def test_unknown_rule_is_replaced(self) -> None:
        """
        A new filter replaces an unavailable one of the same name.
        """
        self.db.set_custom_filters([make_data("Name", "AddonRule")])
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            filter_list = self.load()
        filt = GenericFilterFactory("Person")()
        filt.set_name("Name")
        filter_list.add("Person", filt)
        filter_list.save()
        (stored,) = self.stored()
        self.assertEqual(stored["rules"], [])

        filter_list.get_filters("Person").remove(filt)
        filter_list.save()
        self.assertEqual(self.stored(), [])

    def test_dependents_of_unavailable_filter_are_kept(self) -> None:
        """
        Filters depending on an unavailable filter are not offered either.
        """
        event = make_data("Event", "MatchesPersonFilter", "Direct", "0")
        event["namespace"] = "Event"
        same_name = make_data("Same name", "MatchesFilter", "Addon")
        same_name["namespace"] = "Note"
        hidden = [
            event,
            make_data("Direct", "MatchesFilter", "Addon"),
            make_data("Ancestors", "IsAncestorOfFilterMatch", "Direct"),
            make_data("Addon", "AddonRule"),
        ]
        shown = [make_data("Missing", "MatchesFilter", "No such filter"), same_name]
        self.db.set_custom_filters(hidden + shown)
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            filter_list = self.load()
        self.assertEqual(list(filter_list.get_filters_dict("Person")), ["Missing"])
        self.assertEqual(list(filter_list.get_filters_dict("Note")), ["Same name"])
        self.assertEqual(filter_list.get_filters("Event"), [])
        filter_list.save()
        self.assertCountEqual(self.stored(), hidden + shown)

    def test_circular_dependencies(self) -> None:
        """
        Filters depending on each other can be loaded.
        """
        circle = [
            make_data("A", "MatchesFilter", "B"),
            make_data("B", "MatchesFilter", "A"),
            make_data("Self", "MatchesFilter", "Self"),
        ]
        self.db.set_custom_filters(circle)
        self.assertEqual(len(self.load().get_filters("Person")), 3)

        circle[0]["rules"] += make_data("", "AddonRule")["rules"]
        self.db.set_custom_filters(circle)
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            filter_list = self.load()
        self.assertEqual(list(filter_list.get_filters_dict("Person")), ["Self"])

    def test_rule_name_is_not_evaluated(self) -> None:
        """
        Code in place of a rule name is not executed.
        """
        marker = os.path.join(self.tree_dir, "marker")
        code = f"open({marker!r}, 'w')"
        self.db.set_custom_filters([make_data("Bad", code)])
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            self.assertEqual(self.load().get_filters("Person"), [])
        FilterList("").loadString(
            '<filters><object type="Person"><filter name="Bad">'
            f'<rule class="{code}"/></filter></object></filters>'
        )
        self.assertFalse(os.path.exists(marker))

    def test_read_only(self) -> None:
        """
        Filters of a read only tree can be changed, but are not stored.
        """
        self.db.set_custom_filters([make_data("Stored")])
        self.db.close()
        db = self.open_db(self.tree_dir, DBMODE_R)
        db.set_custom_filters([make_data("Session")])
        self.assertEqual(list(self.load(db).get_filters_dict("Person")), ["Session"])
        db.close()
        db.load(self.tree_dir)
        self.assertEqual(list(self.load(db).get_filters_dict("Person")), ["Stored"])

    def test_proxy(self) -> None:
        """
        A proxy reads and writes the filters of its database.
        """
        self.db.set_custom_filters([make_data("All")])
        proxy = PrivateProxyDb(self.db)
        self.assertEqual(proxy.get_custom_filters(), [make_data("All")])
        filter_list = self.load(proxy)
        filter_list.get_filters("Person").clear()
        filter_list.save()
        self.assertEqual(self.db.get_custom_filters(), [])

    def test_closed_database(self) -> None:
        """
        Without an open tree there are no filters and saving is harmless.
        """
        filter_list = self.load(DummyDb())
        self.assertEqual(filter_list.get_filters("Person"), [])
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            filter_list.save()


# ------------------------------------------------------------
#
# LegacyTest
#
# ------------------------------------------------------------
class LegacyTest(DbFilterListTestCase):
    """
    Test importing the XML file of older versions.
    """

    def test_import(self) -> None:
        """
        Filters are imported completely, including unknown rules.
        """
        self.write_xml("gramps62")
        import_legacy_filters(self.db)
        person, media = self.stored()
        self.assertEqual(
            person,
            {
                "namespace": "Person",
                "name": "A & B",
                "comment": "My comment",
                "function": "or",
                "invert": True,
                "rules": [
                    {
                        "class": "RegExpIdOf",
                        "args": ["^I0001$"],
                        "use_regex": True,
                        "use_case": False,
                    },
                    {
                        "class": "AddonRule",
                        "args": ["x"],
                        "use_regex": False,
                        "use_case": False,
                    },
                ],
            },
        )
        self.assertEqual(media["namespace"], "Media")
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            (loaded,) = self.load().get_filters("Media")
        self.assertEqual(loaded.get_logical_op(), "and")

    def test_newest_older_version_is_used(self) -> None:
        """
        The file of the most recent older version is imported.
        """
        xml = '<filters><object type="Note"><filter name="%s"/></object></filters>'
        for version in ("gramps60", "gramps61", "gramps70"):
            self.write_xml(version, xml % version)
        import_legacy_filters(self.db)
        names = [data["name"] for data in self.stored()]
        self.assertEqual(names, ["gramps61"])

    def test_deleted_filters_do_not_return(self) -> None:
        """
        Nothing is imported once filters were stored, even an empty list.
        """
        self.write_xml("gramps62")
        self.db.set_custom_filters([])
        import_legacy_filters(self.db)
        self.assertEqual(self.db.get_custom_filters(), [])

    def test_missing_or_broken_file(self) -> None:
        """
        Without a valid file nothing is stored, so it can be retried.
        """
        import_legacy_filters(self.db)
        self.assertIsNone(self.db.get_custom_filters())
        self.write_xml("gramps62", LEGACY_XML[:200])
        with self.assertLogs(_dbfilterlist.LOG, "WARNING"):
            import_legacy_filters(self.db)
        self.assertIsNone(self.db.get_custom_filters())


# ------------------------------------------------------------
#
# SwitchTreeTest
#
# ------------------------------------------------------------
class SwitchTreeTest(DbFilterListTestCase):
    """
    Test the current custom filters when opening family trees.
    """

    def test_switch_tree(self) -> None:
        """
        The current filters are always those of the open tree.
        """
        self.db.set_custom_filters([make_data("First")])
        self.db.close()
        other = self.open_db(self.other_tree_dir)
        other.set_custom_filters([make_data("Second")])
        other.close()

        dbstate = DbState()
        manager = CLIManager(dbstate, True, User(auto_accept=True, quiet=True))
        self.addCleanup(dbstate.no_database)
        with (
            patch("gramps.cli.grampscli.recent_files"),
            patch("gramps.cli.grampscli.config.set"),
        ):
            for path, name in (
                (self.tree_dir, "First"),
                (self.other_tree_dir, "Second"),
            ):
                manager.open_activate(path)
                current = filters.CustomFilters.get_filters_dict("Person")
                self.assertEqual(list(current), [name])


if __name__ == "__main__":
    unittest.main()
