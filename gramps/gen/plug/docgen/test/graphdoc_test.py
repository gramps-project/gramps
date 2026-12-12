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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <https://www.gnu.org/licenses/>.
#

"""
Unit tests for ``gramps.gen.plug.docgen.graphdoc``.

Bug 0006556: report generation through the graphviz pipeline used to
fail silently when the output file could not be written (typically
because another process held a lock on it, but also under
permission-denied / disk-full / missing-binary). The fix routes every
renderer exit in graphdoc.py through ``_check_rc``, which raises
:class:`ReportError` on a non-zero return code so the user gets the
same "Could not create %s" message they already see from the other
report backends.

The tests exercise failed launches, missing output and partial writes.
"""

from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from typing import BinaryIO, cast
import unittest
from unittest.mock import patch

from gramps.gen.errors import ReportError
from gramps.gen.plug.docgen import graphdoc
from gramps.gen.plug.docgen.graphdoc import _check_rc


class CheckRcTest(unittest.TestCase):
    """``_check_rc`` is the single funnel that turns a non-zero exit
    into a :class:`ReportError`."""

    def test_zero_rc_is_silent(self):
        # Returning None (i.e. no exception) is the contract on success.
        self.assertIsNone(_check_rc(0, "/tmp/out.svg"))

    def test_nonzero_rc_raises_report_error(self):
        with self.assertRaises(ReportError):
            _check_rc(1, "/tmp/out.svg")

    def test_nonzero_rc_message_names_the_target(self):
        target = "/tmp/locked-output.pdf"
        with self.assertRaises(ReportError) as ctx:
            _check_rc(127, target)
        # ReportError exposes the message via ``.value`` and ``str()``;
        # match the "Could not create <file>" pattern used uniformly
        # across the other docgen backends (rtfdoc, svgdrawdoc, odfdoc).
        message = str(ctx.exception)
        self.assertIn("Could not create", message)
        self.assertIn(target, message)

    def test_any_nonzero_rc_raises(self):
        # POSIX exit-status encodings can produce values other than 1
        # (e.g. os.system's high-byte exit code, or signal-encoded
        # negatives). Anything non-zero must raise.
        for rc in (1, 2, 127, 256, -1, 32512):
            with self.subTest(rc=rc):
                with self.assertRaises(ReportError):
                    _check_rc(rc, "/tmp/out.png")


class GraphdocRenderingTest(unittest.TestCase):
    """Exercise renderer boundaries using fictional graph data and local files."""

    def setUp(self) -> None:
        """Create an existing report whose contents must survive any failure."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "Family tree & notes.png"
        self.output.write_bytes(b"previous")
        self.report = graphdoc.GVPngDoc.__new__(graphdoc.GVPngDoc)
        self.report.note = ""
        self.report._dot = BytesIO()
        self.report.write("digraph Family { First -> Second; ")
        self.report.open(str(self.output))

    def test_failed_renderer_preserves_prior_report(self) -> None:
        """A failed child can write a partial file without replacing the report."""

        def fail(arguments: list[str], **options: object) -> CompletedProcess[bytes]:
            """Emulate a partial renderer failure using an actual staged file."""
            self.assertIsInstance(arguments, list)
            self.assertFalse(options.get("shell"))
            self.assertEqual(arguments, ["dot", "-Tpng"])
            self.assertEqual(
                options["input"], b"digraph Family { First -> Second; }\n\n"
            )
            cast(BinaryIO, options["stdout"]).write(b"partial")
            return CompletedProcess(arguments, 1, b"")

        with patch.object(graphdoc.subprocess, "run", side_effect=fail):
            with self.assertRaises(ReportError):
                self.report.close()
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_missing_binary_and_missing_output_fail_closed(self) -> None:
        """A zero exit code without a file is not a successful export."""
        for result in (FileNotFoundError(), CompletedProcess(["dot"], 0, b"")):
            with patch.object(graphdoc.subprocess, "run", side_effect=[result]):
                with self.assertRaises(ReportError):
                    self.report.close()
        self.assertEqual(self.output.read_bytes(), b"previous")
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_diagnostic_identifies_renderer_without_retaining_graph_data(self) -> None:
        """Identify failed conversion without recording the tree, path or raw stderr."""
        failure = CompletedProcess(["gs"], 2, b"", b"Private fictional content")
        with (
            patch.object(graphdoc.subprocess, "run", return_value=failure),
            self.assertLogs(graphdoc.LOG, level="WARNING") as logs,
            self.assertRaises(ReportError),
        ):
            graphdoc._run_renderer(["gs"], str(self.output))
        self.assertIn("Ghostscript", logs.output[0])
        self.assertIn("2", logs.output[0])
        self.assertNotIn("fictional", logs.output[0])
        self.assertNotIn(self.output.name, logs.output[0])

    def test_bundled_renderer_uses_local_plugins_and_output_stream(self) -> None:
        """A non-ASCII installation and output path need no ANSI conversion."""
        root = self.output.parent / "Łódź 家族"
        library = root / "runtime" / "lib"
        library.mkdir(parents=True)
        (library / "dot.exe").touch()
        destination = root / "Résumé & family.png"
        self.report.open(str(destination))

        def render(arguments: list[str], **options: object) -> CompletedProcess[bytes]:
            """Capture the exact child process boundary without invoking a shell."""
            self.assertEqual(arguments, [str(library / "dot.exe"), "-Tpng"])
            self.assertEqual(options["cwd"], library)
            self.assertEqual(cast(dict[str, str], options["env"])["GVBINDIR"], ".")
            cast(BinaryIO, options["stdout"]).write(b"complete")
            return CompletedProcess(arguments, 0, b"")

        with (
            patch.dict(graphdoc.os.environ, GRAMPS_PORTABLE_ROOT=str(root)),
            patch.object(graphdoc, "__file__", str(root / "app" / "graphdoc.py")),
            patch.object(graphdoc.subprocess, "run", side_effect=render),
        ):
            self.report.close()
        self.assertEqual(destination.read_bytes(), b"complete")


if __name__ == "__main__":
    unittest.main()
