# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 Douglas S. Blank <doug.blank@gmail.com>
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

"""Unittest for config.py"""

import os
import tempfile
import unittest
from pathlib import Path
from ..config import ConfigManager


def callback(*args):
    # args: self, 0, str(setting), None
    # print "Calling callback with:", args
    # self is ConfigManager
    self = args[0]
    self._x = args[2]


TEMP_INI = "./temp.ini"
TEST2_INI = "./test2.ini"


class ConfigurationDataTest(unittest.TestCase):
    def test_nonliteral_settings_keep_defaults(self) -> None:
        """Ignore individual invalid values without discarding neighbouring settings."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.ini"
            path.write_text(
                "[display]\nenabled=False or False\nzoom=int('12')\n"
                "invalid=not a literal\nlegacy=[u'café', {'pair': (-1, None)}]\n",
                encoding="utf-8",
            )
            settings = ConfigManager(str(path))
            settings.register("display.enabled", True)
            settings.register("display.zoom", 120)
            settings.register("display.legacy", [])
            with self.assertLogs(level="WARNING"):
                settings.load()
            self.assertTrue(settings.get("display.enabled"))
            self.assertEqual(settings.get("display.zoom"), 120)
            self.assertNotIn("invalid", settings.data["display"])
            self.assertTrue(settings.save_with_result())
            settings.reset()
            settings.load()
            self.assertEqual(
                settings.get("display.legacy"), ["café", {"pair": (-1, None)}]
            )


class CompleteCheck(unittest.TestCase):
    def tearDown(self):
        os.remove(TEMP_INI)
        os.remove(TEST2_INI)

    def testAll(self):
        self.CM = ConfigManager(TEMP_INI)
        self.CM.register("section.setting1", 1)  # int
        self.CM.register("section.setting2", 3.1415)  # float
        self.CM.register("section.setting3", "String")  # string
        self.CM.register("section.setting4", False)  # boolean

        self.assertEqual(self.CM.get("section.setting1"), 1)
        self.assertEqual(self.CM.get("section.setting2"), 3.1415)
        self.assertEqual(self.CM.get("section.setting3"), "String")
        self.assertFalse(self.CM.get("section.setting4"))

        self.CM.set("section.setting1", 2)
        self.CM.set("section.setting2", 8.6)
        self.CM.set("section.setting3", "Another String")
        self.CM.set("section.setting4", True)

        self.assertEqual(self.CM.get("section.setting1"), 2)
        self.assertEqual(self.CM.get("section.setting2"), 8.6)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")
        self.assertTrue(self.CM.get("section.setting4"))

        # self.assertRaises(AttributeError, self.CM.set, "section.setting1", 2.8)
        # self.assertRaises(AttributeError, self.CM.set, "section.setting2", 2)
        self.assertRaises(AttributeError, self.CM.set, "section.setting3", 6)
        self.assertRaises(AttributeError, self.CM.set, "section.setting4", 1)

        self.assertEqual(self.CM.get("section.setting1"), 2)
        self.assertEqual(self.CM.get("section.setting2"), 8.6)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")
        self.assertTrue(self.CM.get("section.setting4"))

        # Try to set one that doesn't exist:
        self.assertRaises(AttributeError, self.CM.set, "section.setting5", 1)

        self.assertTrue(self.CM.save_with_result())
        self.assertIsNone(self.CM.save())

        self.CM.reset()  # to defaults

        self.assertEqual(self.CM.get("section.setting1"), 1)
        self.assertEqual(
            self.CM.get("section.setting2"), 3.1415, self.CM.get("section.setting2")
        )
        self.assertEqual(self.CM.get("section.setting3"), "String")
        self.assertFalse(self.CM.get("section.setting4"))

        self.CM._x = None

        cbid = self.CM.connect("section.setting1", callback)
        self.assertIsNone(self.CM._x)

        self.CM.set("section.setting1", 1024)
        self.assertEqual(self.CM._x, "1024", "x was '%s'" % self.CM._x)

        self.CM.disconnect(cbid)

        self.CM.set("section.setting1", -1)
        self.assertEqual(self.CM._x, "1024")

        self.CM.reset("section.setting1")
        self.assertEqual(self.CM.get("section.setting1"), 1)

        # No callback:
        self.CM._x = None
        self.CM.set("section.setting1", 200)
        self.assertIsNone(self.CM._x)
        # Now, set one:
        cbid = self.CM.connect("section.setting1", callback)
        # Now, call it:
        self.CM.emit("section.setting1")
        self.assertEqual(self.CM._x, "200")

        self.CM.set("section.setting1", 2)
        self.CM.set("section.setting2", 8.6)
        self.CM.set("section.setting3", "Another String")
        self.CM.set("section.setting4", True)

        self.CM.register("section2.windows-file", r"c:\drive\path\o'malley\file.pdf")
        self.CM.register("section2.list", [1, 2, 3, 4])
        self.CM.register("section2.dict", {"a": "apple", "b": "banana"})
        self.CM.register("section2.unicode", "Raötröme")

        self.CM.save(TEST2_INI)
        self.CM.reset()

        self.assertEqual(
            self.CM.get("section.setting1"), 1, self.CM.get("section.setting1")
        )
        self.assertEqual(self.CM.get("section.setting2"), 3.1415)
        self.assertEqual(self.CM.get("section.setting3"), "String")
        self.assertFalse(self.CM.get("section.setting4"))

        self.CM.load(TEST2_INI)

        self.assertEqual(
            self.CM.get("section.setting1"), 2, self.CM.get("section.setting1")
        )
        self.assertEqual(self.CM.get("section.setting2"), 8.6)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")
        self.assertTrue(self.CM.get("section.setting4"))

        self.assertEqual(
            self.CM.get("section2.windows-file"), r"c:\drive\path\o'malley\file.pdf"
        )
        self.assertEqual(self.CM.get("section2.list"), [1, 2, 3, 4])
        self.assertEqual(self.CM.get("section2.dict"), {"a": "apple", "b": "banana"})
        self.assertEqual(self.CM.get("section2.unicode"), "Raötröme")

        self.assertRaises(AttributeError, self.CM.save, TEST2_INI, comments=123)
        self.assertRaises(
            AttributeError, self.CM.save, TEST2_INI, comments={"key": "pair"}
        )
        self.assertRaises(AttributeError, self.CM.save, TEST2_INI, comments=[123])
        self.assertRaises(
            AttributeError, self.CM.save, TEST2_INI, comments=["line1", 123]
        )

        self.CM.save(TEST2_INI, comments=["test comment1"])
        self.CM.load(TEST2_INI)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")

        self.CM.save(TEST2_INI, comments=["test comment1", "test comment2"])
        self.CM.load(TEST2_INI)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")


class DuplicateOptionSafetyTest(unittest.TestCase):
    """Ensure case-colliding keys and duplicate INI options never wipe settings."""

    def test_save_deduplicates_case_colliding_keys_and_preserves_settings(
        self,
    ) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="gramps-cfg-dup-") as tmpdir:
            ini = os.path.join(tmpdir, "gramps.ini")
            cm = ConfigManager(ini)
            cm.register("interface.workspace-text-scale", 125)
            cm.register("spacing.person", [])
            cm.register("spacing.Person", [])
            cm.set("interface.workspace-text-scale", 150)
            cm.set("spacing.person", [11, 22])
            cm.set("spacing.Person", [33, 44])
            self.assertTrue(cm.save_with_result())

            cm2 = ConfigManager(ini)
            cm2.register("interface.workspace-text-scale", 125)
            cm2.register("spacing.person", [])
            cm2.load()
            self.assertEqual(cm2.get("interface.workspace-text-scale"), 150)
            self.assertEqual(cm2.get("spacing.person"), [11, 22])

    def test_load_recovers_existing_ini_with_duplicate_option(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="gramps-cfg-rec-") as tmpdir:
            ini = os.path.join(tmpdir, "gramps.ini")
            with open(ini, "w", encoding="utf-8") as handle:
                handle.write(
                    "[interface]\nworkspace-text-scale=150\n\n"
                    "[spacing]\nPerson=[1, 2]\nperson=[3, 4]\n"
                )
            cm = ConfigManager(ini)
            cm.register("interface.workspace-text-scale", 125)
            cm.register("spacing.person", [])
            cm.load()
            self.assertEqual(cm.get("interface.workspace-text-scale"), 150)
            self.assertEqual(cm.get("spacing.person"), [3, 4])


if __name__ == "__main__":
    unittest.main()
