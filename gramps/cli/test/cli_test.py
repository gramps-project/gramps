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

"""CLI tests for gramps"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gramps.gen.dbstate import DbState

test_ged = """0 HEAD
1 SOUR min1r.ged min 1-rec
1 SUBM @SUBM1@
1 GEDC
2 VERS 5.5
2 FORM LINEAGE-LINKED
1 CHAR ASCII
0 @I1@ INDI
1 NAME Robin /Fictional/
0 TRLR
"""


class CliFixture(unittest.TestCase):
    """Keep every CLI invocation and its tree inside a test-owned folder."""

    def setUp(self) -> None:
        """Reserve a fresh home, import and export without accessing existing trees."""
        temporary = tempfile.TemporaryDirectory(prefix="gramps-cli-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.source = self.folder / "min1r.ged"
        self.source.write_text(test_ged, encoding="ascii")
        self.export = self.folder / "test_out.ged"

    def invoke(
        self, *arguments: str | Path, status: int = 0, reply: bytes = b""
    ) -> subprocess.CompletedProcess[bytes]:
        """Run the actual command and fail on unexpected exits or exceptions."""
        result = subprocess.run(
            [sys.executable, *arguments],
            input=reply,
            capture_output=True,
            env={**os.environ, "GRAMPSHOME": str(self.folder), "LANGUAGE": "en"},
            timeout=90,
            check=False,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def assert_export(self) -> None:
        """Require the fictional person, not just a GEDCOM header."""
        content = self.export.read_bytes()
        self.assertIn(b" INDI", content)
        self.assertIn(b"Robin /Fictional/", content)


class Test(CliFixture):
    """Exercise both supported command-line entry points."""

    def test1_setup_works(self) -> None:
        """The GEDCOM belongs to this case and no previous export exists."""
        self.assertEqual(self.source.read_text(encoding="ascii"), test_ged)
        self.assertFalse(self.export.exists())

    def test2_exec_CLI(self) -> None:
        """Read and write a GEDCOM using the desktop script."""
        self.invoke("Gramps.py", "-i", self.source, "-e", self.export)
        self.assert_export()

    def test2_exec_cli_m(self) -> None:
        """Read and write a GEDCOM using the Python module."""
        self.invoke("-m", "gramps", "-i", self.source, "-e", self.export)
        self.assert_export()

    def test_failed_report_stops_dependent_export(self) -> None:
        """A failed report must not return success or publish the next export."""
        destination = self.folder / "missing" / "tree.gv"
        result = self.invoke(
            "Gramps.py",
            "-i",
            self.source,
            "-a",
            "report",
            "-p",
            f"name=hourglass_graph,pid=I1,off=dot,of={destination}",
            "-e",
            self.export,
            status=1,
        )
        self.assertIn(b"Failed to write report", result.stderr)
        self.assertFalse(self.export.exists())


class UnicodeTest(unittest.TestCase):
    """Exercise arbitrary Unicode paths without deleting a shared directory."""

    def test4_arbitrary_uncode_path(self) -> None:
        """Preserve the chosen title and path when creating a tree."""
        from gramps.cli.clidbman import CLIDbManager
        from gramps.gen.config import set as setconfig, get as getconfig

        temporary = tempfile.TemporaryDirectory(prefix="gramps-cli-")
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name) / "Γραμσπ"
        folder.mkdir()
        self.addCleanup(setconfig, "database.path", getconfig("database.path"))
        setconfig("database.path", str(folder))
        dbpath, title = CLIDbManager(DbState()).create_new_db_cli("Grämps Tést")
        self.assertEqual(Path(dbpath).parent, folder)
        self.assertEqual(title, "Grämps Tést")


class CLITest(CliFixture):
    """Check named tree persistence across independent processes."""

    def test1a_cli(self) -> None:
        """Retain the fixture on EOF and remove it only after confirmation."""
        self.invoke("Gramps.py", "-C", "Fictional tree", "--import", self.source)
        self.invoke("Gramps.py", "--remove", "Fictional tree")
        self.assertIn(b"Fictional tree", self.invoke("Gramps.py", "-l").stdout)
        self.invoke("Gramps.py", "--remove", "Fictional tree", reply=b"yes\n")
        self.assertNotIn(b"Fictional tree", self.invoke("Gramps.py", "-l").stdout)

    def test1b_cli(self) -> None:
        """Reopen the tree and round-trip the person through native XML."""
        backup = self.folder / "copy.gramps"
        self.invoke("Gramps.py", "-C", "Fictional tree", "--import", self.source)
        self.invoke("Gramps.py", "-O", "Fictional tree", "--export", backup)
        self.assertGreater(backup.stat().st_size, 0)
        self.invoke("Gramps.py", "-i", backup, "-e", self.export)
        self.assert_export()


if __name__ == "__main__":
    unittest.main()
