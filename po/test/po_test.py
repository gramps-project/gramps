#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007 Donald N. Allingham
# Copyright (C) 2010 Jerome Rapinat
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

"""Validate the translation manifests against the native source tree."""

import ast
import re
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KEYWORDS = {
    "_",
    "_T_",
    "trans_text",
    "gettext",
    "ngettext",
    "sgettext",
    "pgettext",
    "npgettext",
}
TRANSLATABLE = re.compile(r"""translatable\s*=\s*["'](?:yes|true|1)["']""", re.I)


def entries(filename: str) -> list[str]:
    """Read only non-comment catalogue entries."""
    lines = (ROOT / "po" / filename).read_text(encoding="utf-8").splitlines()
    return [
        line.strip()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    ]


def has_messages(path: Path) -> bool:
    """Recognise translated GTK properties and literal gettext messages."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix != ".py":
        return bool(TRANSLATABLE.search(text))
    for node in ast.walk(ast.parse(text, filename=str(path))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for match in TRANSLATABLE.finditer(node.value):
                label = node.value[match.end() :].partition(">")[2].partition("<")[0]
                if label.strip() and "%s" not in label:
                    return True
        if not isinstance(node, ast.Call) or not node.args:
            continue
        function = node.func
        if isinstance(function, ast.Name):
            keyword = function.id
        elif isinstance(function, ast.Attribute):
            keyword = function.attr
        else:
            continue
        first = node.args[0]
        if (
            keyword in KEYWORDS
            and isinstance(first, ast.Constant)
            and isinstance(first.value, str)
        ):
            return True
    return False


class TranslationManifestTest(unittest.TestCase):
    """Keep files in one list and prevent production messages being skipped."""

    included = entries("POTFILES.in")
    skipped = entries("POTFILES.skip")
    native = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "gramps").rglob("*")
        if path.suffix in {".py", ".glade", ".ui"}
        and path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(ROOT).parts)
    }

    def test_unique(self) -> None:
        """Report duplicates within a list and conflicts between lists."""
        counts = Counter(self.included + self.skipped)
        self.assertEqual(
            sorted(name for name, count in counts.items() if count > 1), []
        )

    def test_existing(self) -> None:
        """Report deleted files still listed in either manifest."""
        self.assertEqual(
            [
                name
                for name in self.included + self.skipped
                if not (ROOT / name).is_file()
            ],
            [],
        )

    def test_complete(self) -> None:
        """Include every native Python and GTK file in the inventory."""
        self.assertEqual(
            sorted(self.native.difference(self.included, self.skipped)), []
        )

    def test_production_messages(self) -> None:
        """Exclude test-only assertions, not production labels, from extraction."""
        missing = [
            name
            for name in sorted(self.native.difference(self.included))
            if "test" not in Path(name).parts and has_messages(ROOT / name)
        ]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
