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
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from ..config import ConfigManager
from ..utils.configmanager import _replace_with_recovery


class ConfigurationDataTest(unittest.TestCase):
    def test_interrupted_windows_publication_restores_only_missing_target(self) -> None:
        """Do not lose the displaced file or overwrite a second writer's data."""
        for concurrent in (False, True):
            with (
                self.subTest(concurrent=concurrent),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                current, staged = root / "settings.ini", root / "new.ini"
                current.write_bytes(b"previous")
                staged.write_bytes(b"draft")

                def interrupt(source: str, target: str, backup: str) -> None:
                    """Model a failed second move after the original was saved."""
                    self.assertEqual(Path(source), staged)
                    Path(target).rename(backup)
                    if concurrent:
                        Path(target).write_bytes(b"another writer")
                    raise OSError("interrupted move")

                with patch(
                    "gramps.gen.utils.configmanager._windows_replace", interrupt
                ):
                    with self.assertRaisesRegex(OSError, "interrupted move"):
                        _replace_with_recovery(str(staged), str(current))
                self.assertEqual(staged.read_bytes(), b"draft")
                self.assertEqual(
                    current.read_bytes(),
                    b"another writer" if concurrent else b"previous",
                )
                self.assertEqual(
                    [
                        entry.read_bytes()
                        for entry in root.glob(".gramps-previous-*/original")
                    ],
                    [b"previous"] if concurrent else [],
                )

    def test_windows_publication_does_not_remove_an_unrelated_backup(self) -> None:
        """Only clean the exact file that was the destination at publication."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current, staged = root / "settings.ini", root / "new.ini"
            current.write_bytes(b"previous")
            staged.write_bytes(b"draft")

            def substitute(source: str, target: str, backup: str) -> None:
                """Keep a different entry in the backup location."""
                Path(backup).write_bytes(b"other")
                Path(source).replace(target)

            with (
                patch("gramps.gen.utils.configmanager._windows_replace", substitute),
                self.assertLogs("gramps.gen.utils.configmanager", level="WARNING"),
            ):
                _replace_with_recovery(str(staged), str(current))
            self.assertEqual(current.read_bytes(), b"draft")
            (backup,) = root.glob(".gramps-previous-*/original")
            self.assertEqual(backup.read_bytes(), b"other")

    def test_in_memory_manager_requires_explicit_destination(self) -> None:
        """An unsaved preferences draft has no implicit filesystem target."""
        settings = ConfigManager()
        settings.register("display.zoom", 125)
        settings.init()
        self.assertFalse(settings.save_with_result())
        self.assertEqual(settings["display.zoom"], 125)

    def test_stored_switches_require_explicit_values(self) -> None:
        """A nonempty string, container or out-of-range number is not consent."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "permissions.ini"
            for stored, expected in (
                ("'False'", False),
                ("'0'", False),
                ("0", False),
                ("False", False),
                ("'invalid'", False),
                ("[True]", False),
                ("2", False),
                ("True", True),
                ("1", True),
                ("'1'", True),
                ("'True'", True),
            ):
                with self.subTest(stored=stored):
                    path.write_text(
                        f"[familysearch]\nwebsite-writes={stored}\n"
                        f"[behavior]\naddons-allow-install={stored}\n",
                        encoding="utf-8",
                    )
                    settings = ConfigManager(path)
                    settings.register("familysearch.website-writes", False)
                    settings.register("behavior.addons-allow-install", False)
                    settings.load()
                    self.assertIs(settings.get("familysearch.website-writes"), expected)
                    self.assertIs(
                        settings.get("behavior.addons-allow-install"), expected
                    )

    def test_project_switches_and_incomplete_rows(self) -> None:
        """Retain valid neighbours and disable ambiguous add-on sources."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "projects.ini"
            path.write_text(
                "[behavior]\naddons-projects=[None, ['broken'], ['missing', None, True],"
                "('Local', 'local', 'False'), ['Other', 'other', 'unknown'],"
                "['Active', 'active', 1]]\n",
                encoding="utf-8",
            )
            settings = ConfigManager(path)
            settings.register("behavior.addons-projects", [])
            settings.load()
            expected = [
                ["Local", "local", False],
                ["Other", "other", False],
                ["Active", "active", True],
            ]
            self.assertEqual(settings.get("behavior.addons-projects"), expected)
            self.assertTrue(settings.save_with_result())
            settings.reset()
            settings.load()
            self.assertEqual(settings.get("behavior.addons-projects"), expected)

    def test_legacy_conversion_failure_preserves_neighbouring_settings(self) -> None:
        """One invalid pre-3.2 number cannot interrupt first launch."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "keys.ini"
            path.write_text("[display]\nscale=unknown\nzoom=130\n", encoding="utf-8")
            settings = ConfigManager(path)
            settings.register("display.scale", 120)
            settings.register("display.zoom", 100)
            with self.assertLogs(level="WARNING"):
                settings.load(oldstyle=True)
            self.assertEqual(settings.get("display.scale"), 120)
            self.assertEqual(settings.get("display.zoom"), 130)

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
    def testAll(self) -> None:
        """Round-trip settings and observe callbacks without using working files."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        alternate = Path(temporary.name) / "alternate.ini"
        self.CM = ConfigManager(Path(temporary.name) / "preferences.ini")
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
        legacy_save: Callable[[], object] = self.CM.save
        self.assertIsNone(legacy_save())

        self.CM.reset()  # to defaults

        self.assertEqual(self.CM.get("section.setting1"), 1)
        self.assertEqual(
            self.CM.get("section.setting2"), 3.1415, self.CM.get("section.setting2")
        )
        self.assertEqual(self.CM.get("section.setting3"), "String")
        self.assertFalse(self.CM.get("section.setting4"))

        updates: list[str] = []

        def cb_update(
            manager: ConfigManager, index: int, value: str, data: None
        ) -> None:
            """Record each notification without mutating the manager."""
            self.assertIs(manager, self.CM)
            self.assertEqual(index, 0)
            self.assertIsNone(data)
            updates.append(value)

        cbid = self.CM.connect("section.setting1", cb_update)
        self.assertEqual(updates, [])

        self.CM.set("section.setting1", 1024)
        self.assertEqual(updates, ["1024"])

        self.CM.disconnect(cbid)

        self.CM.set("section.setting1", -1)
        self.assertEqual(updates, ["1024"])

        self.CM.reset("section.setting1")
        self.assertEqual(self.CM.get("section.setting1"), 1)

        # No callback:
        updates.clear()
        self.CM.set("section.setting1", 200)
        self.assertEqual(updates, [])
        # Now, set one:
        cbid = self.CM.connect("section.setting1", cb_update)
        # Now, call it:
        self.CM.emit("section.setting1")
        self.assertEqual(updates, ["200"])

        self.CM.set("section.setting1", 2)
        self.CM.set("section.setting2", 8.6)
        self.CM.set("section.setting3", "Another String")
        self.CM.set("section.setting4", True)

        self.CM.register("section2.windows-file", r"c:\drive\path\o'malley\file.pdf")
        self.CM.register("section2.list", [1, 2, 3, 4])
        self.CM.register("section2.dict", {"a": "apple", "b": "banana"})
        self.CM.register("section2.unicode", "Raötröme")

        self.CM.save(alternate)
        self.CM.reset()

        self.assertEqual(
            self.CM.get("section.setting1"), 1, self.CM.get("section.setting1")
        )
        self.assertEqual(self.CM.get("section.setting2"), 3.1415)
        self.assertEqual(self.CM.get("section.setting3"), "String")
        self.assertFalse(self.CM.get("section.setting4"))

        self.CM.load(alternate)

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

        self.assertRaises(AttributeError, self.CM.save, alternate, comments=123)
        self.assertRaises(
            AttributeError, self.CM.save, alternate, comments={"key": "pair"}
        )
        self.assertRaises(AttributeError, self.CM.save, alternate, comments=[123])
        self.assertRaises(
            AttributeError, self.CM.save, alternate, comments=["line1", 123]
        )

        self.CM.save(alternate, comments=["test comment1"])
        self.CM.load(alternate)
        self.assertEqual(self.CM.get("section.setting3"), "Another String")

        self.CM.save(alternate, comments=["test comment1", "test comment2"])
        self.CM.load(alternate)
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
