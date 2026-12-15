#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps Development Team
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
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Check AIO startup and packaging without launching the installed application."""

# -------------------------------------------------------------------------
# Python modules
# -------------------------------------------------------------------------
import ctypes
from ctypes import wintypes
from hashlib import sha256
import importlib.metadata
import io
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
import zipfile

# -------------------------------------------------------------------------
# Gramps specific
# -------------------------------------------------------------------------
from aio import check_pip, grampsaio
from scripts import build_portable_desktop as portable


# -------------------------------------------------------------------------
# StartupTest
# -------------------------------------------------------------------------
class StartupTest(unittest.TestCase):
    """Check resources, native mutex lifetime and failure reporting."""

    def test_offline_runtime_input_identity(self) -> None:
        """Only unpack the bytes whose digest was reviewed for the build."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "example.whl"
            digest = sha256(b"fixture").hexdigest()
            with self.assertRaises(ValueError):
                portable._verified_input(source, digest)
            source.write_bytes(b"fixture")
            self.assertEqual(portable._verified_input(source, digest), b"fixture")
            source.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                portable._verified_input(source, digest)

    def test_release_excludes_transient_source_files(self) -> None:
        """A concurrent CLI run or private scratch file must not enter Setup."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            tests = root / "gramps/cli/test"
            tests.mkdir(parents=True)
            names = {
                "cli_test.py",
                "min1r.ged",
                "copy.gramps",
                "test_out.ged",
                "local.py",
                "fixture.ged",
                "gramps-gedcom-scratch",
            }
            for name in names:
                (tests / name).touch()
            listing = b"gramps/__init__.py\0gramps/cli/test/cli_test.py\0gramps/cli/test/fixture.ged\0"
            with (
                patch.object(portable, "SOURCE", root),
                patch.object(subprocess, "check_output", return_value=listing),
            ):
                exclude = portable._source_filter(True)
                self.assertEqual(
                    exclude(str(tests), list(names)),
                    names - {"cli_test.py", "fixture.ged"},
                )
                self.assertEqual(
                    exclude(str(root / "gramps"), ["cli", "scratch"]), {"scratch"}
                )
                self.assertEqual(
                    exclude(str(root / "docs"), ["ux", "draft.md"]), {"ux", "draft.md"}
                )
                offline = portable._source_filter(False)
                self.assertEqual(
                    offline(str(tests), list(names)),
                    names - {"local.py", "cli_test.py", "fixture.ged"},
                )
            with patch.object(subprocess, "check_output", return_value=b""):
                with self.assertRaises(ValueError):
                    portable._source_filter(True)

    def test_runtime_import_precedence(self) -> None:
        """An old frozen module or metadata must not shadow its replacement."""
        for name in (
            "PIL/Image.py",
            "bsddb3/__init__.pyc",
            "bsddb3._pybsddb" + portable.PYTHON_EXT,
            "bsddb3-6.2.9.dist-info/METADATA",
            "libdb-6.2.dll",
            "berkeleydb/db.pyc",
            "pillow-12.3.0.dist-info/METADATA",
            "certifi/__init__.pyc",
            "urllib3-2.7.0.dist-info/RECORD",
            "orjson.orjson.cp314-mingw_x86_64_ucrt_gnu.pyd",
            "setuptools/_vendor/packaging/__init__.py",
            "_distutils_hack/__init__.pyc",
            "pip/_vendor/certifi/cacert.pem",
            "__main__pip.pyc",
            "keyring/__init__.pyc",
            "jaraco_context-6.0.0.dist-info/METADATA",
            "win32ctypes/__init__.py",
            "libexpat-1.dll",
        ):
            self.assertTrue(portable._retired(name), name)
        for name in (
            "urllib/request.pyc",
            "_json.pyd",
            "json/__init__.pyc",
            "pipeline.py",
            "libdbus-1-3.dll",
        ):
            self.assertFalse(portable._retired(name), name)

    def test_portable_base_restages_only_pinned_licences(self) -> None:
        """A prior Setup must not pre-empt exclusive writes of reviewed licences."""
        licences = [portable.EXPAT_LICENSE]
        licences.extend(package + ".LICENSE" for package in portable.UCRT_PACKAGES)
        for licence in licences:
            self.assertTrue(portable._retired(licence), licence)
            self.assertTrue(portable._retired(licence.swapcase()), licence)
            self.assertFalse(portable._retired("vendor/" + licence), licence)
        for name in ("other.LICENSE", "expat-other.LICENSE", "python-legacy.LICENSE"):
            self.assertFalse(portable._retired(name), name)

    def test_incomplete_legacy_binding(self) -> None:
        """Reject missing wrappers, foreign ABIs and incomplete attribution."""
        metadata = "berkeleydb-18.1.21.dist-info/"
        extension = "berkeleydb/_berkeleydb" + portable.PYTHON_EXT
        files = {
            metadata + "METADATA": b"Name: berkeleydb\nVersion: 18.1.21\n",
            metadata + "licenses/libdb/LICENSE": b"licence",
            metadata + "SOURCE.txt": b"source",
            "berkeleydb/__init__.py": b"from . import db",
            "berkeleydb/db.py": b"from ._berkeleydb import *",
            extension: b"fixture",
        }
        for missing in files:
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "fixture.zip"
                with zipfile.ZipFile(source, "x") as archive:
                    for name, content in files.items():
                        if name != missing:
                            archive.writestr(name, content)
                    if missing == extension:
                        archive.writestr("berkeleydb/_berkeleydb.cp313.pyd", b"other")
                digest = sha256(source.read_bytes()).hexdigest()
                package = {"berkeleydb": ("18.1.21", source.name, digest)}
                with (
                    patch.object(portable, "RUNTIME_PACKAGES", package),
                    self.assertRaisesRegex(ValueError, "Unexpected contents"),
                ):
                    portable._stage_dependencies(root, root)
                self.assertFalse((root / "lib").exists())

    def test_affected_xml_package_cannot_create_an_output(self) -> None:
        """Both Windows delivery paths reject affected packages before writing."""
        for version in ("2.8.4", "2.9.0", "2.11.0"):
            packages = {"expat-" + version + "-1": ("fixture", ("libexpat-1.dll",))}
            with (
                self.subTest(version=version),
                patch.object(portable, "UCRT_PACKAGES", packages),
                patch.object(portable, "_reserved_target") as reserve,
            ):
                for build in (portable.build, portable.build_setup):
                    with self.assertRaisesRegex(ValueError, "withheld"):
                        build("fictional", Path.cwd(), Path.cwd(), None)
                reserve.assert_not_called()

    def test_xml_substitution_rejected_before_loading(self) -> None:
        """A package reporting the same version cannot replace the patched DLL."""
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(subprocess, "run") as run,
        ):
            library = Path(folder).resolve()
            for name in (portable.EXPAT_DLL, "libexpat-1.dll"):
                (library / name).write_bytes(b"expat_2.11.0")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                portable._require_xml_package(library)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                portable._check_xml_runtime(library)
            run.assert_not_called()

    def test_xml_runtime_requires_wide_position_functions(self) -> None:
        """An incompatible XML library must stop the build before delivery."""
        symbols = [
            "XML_GetCurrentByteIndex64",
            "XML_GetCurrentColumnNumber64",
            "XML_GetCurrentLineNumber64",
            "XML_GetInputContext64",
        ]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(subprocess, "run") as run,
            patch.object(portable, "_verified_input", return_value=b"fixture"),
        ):
            library = Path(folder).resolve()
            (library / "libexpat-1.dll").touch()
            for index, missing in enumerate(symbols, 1):
                run.return_value = subprocess.CompletedProcess(
                    [], index, b"expat_2.11.0"
                )
                with (
                    self.subTest(missing=missing),
                    self.assertRaisesRegex(ValueError, missing),
                ):
                    portable._check_xml_runtime(library)
            run.return_value = subprocess.CompletedProcess([], 0, b"expat_2.8.4")
            with self.assertRaisesRegex(ValueError, "pinned release"):
                portable._check_xml_runtime(library)
            run.return_value = subprocess.CompletedProcess([], 0, b"expat_2.11.0")
            portable._check_xml_runtime(library)

    @unittest.skipUnless(sys.version_info >= (3, 14), "Python 3.14 runtime builder")
    def test_credential_library_integrity(self) -> None:
        """Do not ship changed library files or paths from the build environment."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "keyring"
            package.mkdir()
            metadata = root / "keyring-1.0.dist-info"
            metadata.mkdir()
            (metadata / "METADATA").write_text(
                "Name: keyring\nVersion: 1.0\n", encoding="utf-8"
            )
            (package / "__init__.py").write_bytes(b"changed")
            distribution = importlib.metadata.PathDistribution(metadata)
            for filename in ("keyring/__init__.py", "other/module.py", "C:/outside"):
                (metadata / "RECORD").write_text(
                    f"{filename},sha256=invalid,7\n", encoding="utf-8"
                )
                with self.subTest(filename=filename), self.assertRaises(ValueError):
                    portable._copy_distribution(
                        distribution, "keyring", root / "target"
                    )
            self.assertFalse((root / "target").exists())

    @unittest.skipUnless(sys.version_info >= (3, 14), "Python 3.14 runtime builder")
    def test_runtime_member_names(self) -> None:
        """Reject traversal, Windows aliases, links and case-folded collisions."""
        for name in (
            "../outside",
            "A/NUL",
            "A/a:stream",
            "C:/path",
            "a\\b",
            "/a",
            "A//b",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                portable._member_path(name, set())
        for link in (False, True):
            with self.subTest(link=link), io.BytesIO() as buffer:
                with zipfile.ZipFile(buffer, "w") as archive:
                    if link:
                        member = zipfile.ZipInfo("package/file")
                        member.external_attr = 0o120777 << 16
                        archive.writestr(member, b"other")
                    else:
                        archive.writestr("pkg/File", b"one")
                        archive.writestr("pkg/file", b"two")
                with zipfile.ZipFile(buffer) as archive, self.assertRaises(ValueError):
                    list(portable._zip_files(archive))

    def test_source_environment_is_unchanged(self) -> None:
        """Unfrozen source runs retain their interpreter's environment."""
        original_path = sys.path[:]
        with (
            patch.object(sys, "frozen", False, create=True),
            patch.dict(os.environ, {"SSL_CERT_FILE": "custom.pem"}, clear=True),
        ):
            grampsaio.configure_environment()
            self.assertEqual(os.environ["SSL_CERT_FILE"], "custom.pem")
            self.assertEqual(sys.path, original_path)

    def test_frozen_resources_and_certificates(self) -> None:
        """A frozen launcher uses the certificate path packaged by setup.py."""
        with tempfile.TemporaryDirectory(prefix="gramps-aio-") as temporary:
            directory = Path(temporary)
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(directory / "grampsw.exe")),
                patch.object(sys, "path", sys.path[:]),
                patch.dict(os.environ, {}, clear=True),
            ):
                grampsaio.configure_environment()
                self.assertEqual(
                    os.environ["SSL_CERT_FILE"],
                    str(directory / "etc" / "ssl" / "cert.pem"),
                )
                self.assertEqual(
                    ssl.get_default_verify_paths().openssl_cafile_env, "SSL_CERT_FILE"
                )
                self.assertEqual(
                    os.environ["GRAMPS_RESOURCES"], str(directory / "share")
                )
                self.assertEqual(
                    os.environ["PATH"].split(os.pathsep)[:2],
                    [str(directory), str(directory / "lib")],
                )

    @unittest.skipUnless(sys.platform == "win32", "Windows mutex API")
    def test_real_mutex_lifetime(self) -> None:
        """A second instance is rejected until the original handle is closed."""
        name = "gramps-aio-test-" + uuid.uuid4().hex
        with patch.object(grampsaio.atexit, "register") as register:
            self.assertTrue(grampsaio.acquire_instance_lock(name))
            close, handle = register.call_args.args
            try:
                self.assertEqual(close.argtypes, [wintypes.HANDLE])
                self.assertFalse(grampsaio.acquire_instance_lock(name))
                self.assertEqual(register.call_count, 1)
            finally:
                self.assertTrue(close(handle))
            self.assertTrue(grampsaio.acquire_instance_lock(name))
            close, handle = register.call_args.args
            self.assertTrue(close(handle))

    @unittest.skipUnless(sys.platform == "win32", "Windows mutex API")
    def test_pointer_sized_handle_is_preserved(self) -> None:
        """Handles above 32 bits reach CloseHandle without truncation."""
        handle = 0x123456789ABC
        kernel = Mock()
        kernel.CreateMutexW.return_value = handle
        with (
            patch.object(ctypes, "WinDLL", return_value=kernel),
            patch.object(ctypes, "get_last_error", return_value=183),
        ):
            self.assertFalse(grampsaio.acquire_instance_lock())
        self.assertIs(kernel.CreateMutexW.restype, wintypes.HANDLE)
        kernel.CloseHandle.assert_called_once_with(handle)

    @unittest.skipUnless(sys.platform == "win32", "Windows mutex API")
    def test_mutex_creation_error_is_reported(self) -> None:
        """Failed mutex creation must not silently permit another instance."""
        kernel = Mock()
        kernel.CreateMutexW.return_value = None
        with (
            patch.object(ctypes, "WinDLL", return_value=kernel),
            patch.object(ctypes, "get_last_error", return_value=5),
            self.assertRaises(OSError),
        ):
            grampsaio.acquire_instance_lock()


# -------------------------------------------------------------------------
# FrozenPipTest
# -------------------------------------------------------------------------
class FrozenPipTest(unittest.TestCase):
    """Check packaging failures that the old shell smoke check ignored."""

    def test_success(self) -> None:
        """Both pip version and dependency-resolution commands are required."""
        result = subprocess.CompletedProcess([], 0, "OK", "")
        with patch.object(check_pip.subprocess, "run", return_value=result) as run:
            self.assertTrue(check_pip.check_pip("pip.exe"))
            self.assertEqual(run.call_count, 2)

    def test_nonzero_exit_without_traceback(self) -> None:
        """Ordinary pip errors must stop packaging too."""
        result = subprocess.CompletedProcess([], 1, "", "ERROR: resolution failed")
        with (
            patch.object(check_pip.subprocess, "run", return_value=result),
            self.assertLogs(check_pip.LOG, level="ERROR"),
        ):
            self.assertFalse(check_pip.check_pip("pip.exe"))

    def test_traceback_despite_zero_exit(self) -> None:
        """A frozen bootstrap may emit an exception without an exit failure."""
        result = subprocess.CompletedProcess([], 0, "", "ModuleNotFoundError: missing")
        with (
            patch.object(check_pip.subprocess, "run", return_value=result),
            self.assertLogs(check_pip.LOG, level="ERROR"),
        ):
            self.assertFalse(check_pip.check_pip("pip.exe"))

    def test_process_failure(self) -> None:
        """Missing executables and hung subprocesses fail the build check."""
        for error in (
            FileNotFoundError("missing pip"),
            subprocess.TimeoutExpired([], 120),
        ):
            with (
                self.subTest(error=type(error).__name__),
                patch.object(check_pip.subprocess, "run", side_effect=error),
                self.assertLogs(check_pip.LOG, level="ERROR"),
            ):
                self.assertFalse(check_pip.check_pip("pip.exe"))
