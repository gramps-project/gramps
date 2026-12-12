#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Retain actual registration decisions without changing plugin acceptance."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import runpy
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import VERSION_DIR_NAME
from gramps.gen.plug._pluginreg import (
    IMPORT,
    PluginRegister,
    VERSION_TUPLE,
    valid_plugin_version,
)
from gramps.gen.plug._import import ImportPlugin
from gramps.gen.plug._importanalysis import ImportAnalysis
from gramps.gen.plug._manager import BasePluginManager
from gramps.gen.plug.utils import load_addon_file


# -------------------------------------------------------------------------
# RegistrationIssueTest
# -------------------------------------------------------------------------
class RegistrationIssueTest(unittest.TestCase):
    """Scan temporary registration files using an isolated registry singleton."""

    def setUp(self) -> None:
        """Substitute the registry, never load the implementation module."""
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        with patch.object(PluginRegister, "_PluginRegister__instance", 1):
            self.registry = PluginRegister()
        registry_patch = patch.object(
            PluginRegister, "get_instance", return_value=self.registry
        )
        registry_patch.start()
        self.addCleanup(registry_patch.stop)
        self.root = Path(self.folder.name)
        self.path = self.root / "fixture.gpr.py"
        self.version = ".".join(str(part) for part in VERSION_TUPLE[:2])
        (self.root / "fixture.py").write_text(
            "raise RuntimeError('Must not execute')\n", encoding="utf-8"
        )

    def registration(self, **overrides: object) -> str:
        """Return a valid native registration with selected rejection triggers."""
        values: dict[str, object] = dict(
            id="Fixture",
            name="Fictional extension",
            version="1.0",
            gramps_target_version=self.version,
            status=3,
            fname="fixture.py",
        )
        values.update(overrides)
        return (
            "register(GRAMPLET, "
            + ", ".join(f"{key}={value!r}" for key, value in values.items())
            + ")\n"
        )

    def scan(self, content: str) -> None:
        """Exercise the real scanner while retaining diagnostics locally."""
        self.path.write_text(content, encoding="utf-8")
        with redirect_stdout(StringIO()):
            self.registry.scan_dir(str(self.root), [self.path.name])

    def test_desktop_compatibility(self) -> None:
        """Retain the existing profile and check both add-on API lines."""
        self.assertEqual(VERSION_DIR_NAME, "gramps61")
        for version in ("6.1", "6.1.0", "7.0", "7.0.0"):
            with self.subTest(version=version):
                self.assertTrue(valid_plugin_version(version))
        for unsupported in (None, "7.x", "7..0", "6.0", "6.1.99", "7.0.99", "7.1"):
            with self.subTest(version=unsupported):
                self.assertFalse(valid_plugin_version(unsupported))
        self.scan(self.registration(gramps_target_version="6.1"))
        self.assertIsNotNone(self.registry.get_plugin("Fixture"))

    def test_startup_order_and_blocked_dependencies(self) -> None:
        """Respect registration order on each pass and reject partial activation."""
        with patch.object(BasePluginManager, "_BasePluginManager__instance", 1):
            manager = BasePluginManager()
        entries = [
            SimpleNamespace(id=key, depends_on=dependencies)
            for key, dependencies in (
                ("Last", ["First", "Middle"]),
                ("Middle", ["First"]),
                ("First", ["External"]),
                ("Other", []),
                ("After", ["Middle"]),
            )
        ]
        selected = {entry.id for entry in entries}
        with (
            patch.object(self.registry, "filter_load_on_reg", return_value=entries),
            patch.object(manager, "is_loaded", side_effect={"External"}.__contains__),
            patch.object(manager, "load_plugin", return_value=object()) as load,
        ):
            manager.reg_plugins(str(self.root), load_on_reg=True, load_ids=selected)
            self.assertEqual(
                [call.args[0].id for call in load.call_args_list],
                ["First", "Other", "Middle", "After", "Last"],
            )
            load.reset_mock()
            entries[2].depends_on = ["Middle"]
            with self.assertRaisesRegex(ImportError, "Last, Middle, First, After"):
                manager.reg_plugins(str(self.root), load_on_reg=True, load_ids=selected)
            load.assert_not_called()

    def test_install_supported_archive_formats(self) -> None:
        """Install valid base and desktop registrations into a temporary profile."""
        target = self.root / "installed"
        zipped = self.root / "fixture.zip"
        tarred = self.root / "fixture.tgz"
        with zipfile.ZipFile(zipped, "w") as archive:
            archive.writestr("Fixture/fixture.gpr.py", self.registration())
            archive.writestr("Fixture/fixture.py", b"first")
        with tarfile.open(tarred, "w:gz") as update:
            for name, payload in (
                (
                    "fixture.gpr.py",
                    self.registration(gramps_target_version="6.1").encode(),
                ),
                ("fixture.py", b"second"),
            ):
                entry = tarfile.TarInfo("Fixture/" + name)
                entry.size = len(payload)
                update.addfile(entry, BytesIO(payload))
        with patch("gramps.gen.plug.utils.USER_PLUGINS", str(target)):
            for package, expected in ((zipped, b"first"), (tarred, b"second")):
                directories: list[str] = []
                self.assertTrue(
                    load_addon_file(str(package), installed_directories=directories)
                )
                self.assertEqual(directories, [str(target / "Fixture")])
                self.assertEqual((target / "Fixture/fixture.py").read_bytes(), expected)

    def test_incompatible_registration_does_not_replace_existing_files(self) -> None:
        """Reject a mixed release and an unreadable archive before publication."""
        target = self.root / "installed"
        target.mkdir()
        installed = target / "fixture.gpr.py"
        installed.write_bytes(b"current")
        package = self.root / "fixture.zip"
        invalid = self.registration(gramps_target_version="8.0")
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("fixture.gpr.py", self.registration() + invalid)
        messages: list[str] = []
        with patch("gramps.gen.plug.utils.USER_PLUGINS", str(target)):
            self.assertFalse(load_addon_file(str(package), messages.append))
            self.assertIn("incompatible", messages[-1])
            package.write_bytes(b"incomplete")
            self.assertFalse(load_addon_file(str(package), messages.append))
        self.assertEqual(installed.read_bytes(), b"current")

    def test_rejections_preserve_reason_and_clear_after_repair(self) -> None:
        """Compatibility, release policy and missing files retain different states."""
        self.registry.stable_only = True
        for change, code in (
            ({"gramps_target_version": "0.0"}, "version"),
            ({"status": 0}, "policy"),
            ({"fname": "missing.py"}, "missing"),
            ({"fname": "invalid.ext"}, "registration"),
        ):
            with self.subTest(code=code):
                self.scan(self.registration(**change))
                issues = self.registry.get_registration_issues()
                self.assertEqual(len(issues), 1)
                self.assertEqual(issues[0].code, code)
                self.assertIsNotNone(issues[0].plugin)
                self.assertIsNone(self.registry.get_plugin("Fixture"))
        self.scan(self.registration())
        self.assertEqual(self.registry.get_registration_issues(), ())
        self.assertIsNotNone(self.registry.get_plugin("Fixture"))

    def test_file_failure_and_requirement_failure_are_retained(self) -> None:
        """Malformed metadata still has a file row when no plugin object exists."""
        self.scan("This is invalid Python!\n")
        issue = self.registry.get_registration_issues()[0]
        self.assertIsNone(issue.plugin)
        self.assertEqual(issue.path, str(self.path))
        with patch(
            "gramps.gen.plug._pluginreg.Requirements.check_plugin", return_value=False
        ):
            self.scan(self.registration())
        self.assertEqual(
            self.registry.get_registration_issues()[0].code, "requirements"
        )
        snapshot = self.registry.get_registration_issues()
        self.registry.clear_registration_issues()
        self.assertEqual(self.registry.get_registration_issues(), ())
        self.assertEqual(len(snapshot), 1)

    def test_optional_analyzer_registration_preserves_importer_metadata(self) -> None:
        """An importer can declare a named analyzer without executing either function."""
        content = self.registration(
            import_function="read_data", import_analyser="analyse_data"
        ).replace("register(GRAMPLET,", "register(IMPORT,", 1)
        self.scan(content)
        plugin = self.registry.get_plugin("Fixture")
        self.assertIsNotNone(plugin)
        self.assertEqual(plugin.ptype, IMPORT)
        self.assertEqual(plugin.import_function, "read_data")
        self.assertEqual(plugin.import_analyser, "analyse_data")

    def test_import_analyzer_metadata_is_rejected_for_other_plugins(self) -> None:
        """The optional analysis hook belongs only to importer registration."""
        content = self.registration(import_analyser="analyse_data")
        self.scan(content)
        self.assertEqual(
            self.registry.get_registration_issues()[0].code, "registration"
        )
        content = self.registration(
            import_analysis_unavailable_reason="Fictional assessment explanation"
        )
        self.scan(content)
        self.assertEqual(
            self.registry.get_registration_issues()[0].code, "registration"
        )

    def test_import_plugin_constructor_remains_backward_compatible(self) -> None:
        """Legacy plugins default to no analysis and optional hooks remain attached."""
        importer = lambda database, filename, user: None
        analyzer = lambda source, *, limits, cancelled: ImportAnalysis(None)
        legacy = ImportPlugin("Legacy", "Fictional importer", importer, "ged")
        capable = ImportPlugin(
            "Capable", "Fictional importer", importer, "ged", analyzer
        )
        explained = ImportPlugin(
            "Explained",
            "Fictional importer",
            importer,
            "def",
            analysis_unavailable_reason="Companion files are required.",
        )
        self.assertIsNone(legacy.get_import_analyser())
        self.assertIsNone(legacy.get_analysis_unavailable_reason())
        self.assertIs(capable.get_import_function(), importer)
        self.assertIs(capable.get_import_analyser(), analyzer)
        self.assertEqual(
            explained.get_analysis_unavailable_reason(),
            "Companion files are required.",
        )

    def test_manager_binds_registered_analyzer_to_selected_importer(self) -> None:
        """Plugin loading resolves the optional hook alongside the importer."""
        importer = Mock()
        analyzer = Mock()
        metadata = Mock(
            id="Fictional GEDCOM",
            name="Fictional GEDCOM",
            description="Test importer",
            import_function="read_data",
            import_analyser="analyse_data",
            import_analysis_unavailable_reason="Review cannot inspect this format.",
            extension="ged",
        )
        module = Mock(read_data=importer, analyse_data=analyzer)
        with patch.object(BasePluginManager, "_BasePluginManager__instance", 1):
            manager = BasePluginManager()
        with (
            patch.object(manager, "get_reg_importers", return_value=[metadata]),
            patch.object(manager, "load_plugin", return_value=module),
            patch("gramps.gen.plug._manager.config.get", return_value=[]),
        ):
            plugins = manager.get_import_plugins()
        self.assertEqual(len(plugins), 1)
        self.assertIs(plugins[0].get_import_function(), importer)
        self.assertIs(plugins[0].get_import_analyser(), analyzer)
        self.assertEqual(
            plugins[0].get_analysis_unavailable_reason(),
            "Review cannot inspect this format.",
        )

    def test_builtin_registration_retains_format_and_geneweb_analyzers(self) -> None:
        """The built-in registration module loads all formats and exact hooks."""
        registrations = []

        def newplugin():
            """Collect registration metadata without changing the global registry."""
            plugin = SimpleNamespace()
            registrations.append(plugin)
            return plugin

        registration_file = (
            Path(__file__).resolve().parents[4]
            / "gramps"
            / "plugins"
            / "importer"
            / "import.gpr.py"
        )
        with patch("gramps.gen.plug._pluginreg.newplugin", side_effect=newplugin):
            runpy.run_path(str(registration_file))
        plugins = {plugin.id: plugin for plugin in registrations}
        self.assertIn("im_ged", plugins)
        self.assertEqual(plugins["im_ged"].import_analyser, "analyse_import")
        self.assertIn("im_geneweb", plugins)
        self.assertEqual(plugins["im_geneweb"].import_analyser, "analyse_import")
        self.assertIn("im_grdb", plugins)
        self.assertFalse(hasattr(plugins["im_grdb"], "import_analyser"))
        self.assertIn(
            "cannot import GRDB files directly",
            plugins["im_grdb"].import_analysis_unavailable_reason,
        )
        self.assertIn(
            "companion files", plugins["im_progen"].import_analysis_unavailable_reason
        )


if __name__ == "__main__":
    unittest.main()
