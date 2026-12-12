#! /usr/bin/env python3
#
# update_po - a gramps tool to update translations
#
# Copyright (C) 2006-2006  Kees Bakker
# Copyright (C) 2006       Brian Matherly
# Copyright (C) 2008       Stephen George
# Copyright (C) 2012
# Copyright (C) 2020       Nick Hall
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
update_po.py for Gramps translations.

Examples:
   python update_po.py -t

      Tests if 'gettext' and 'python' are well configured.

   python update_po.py -h

      Calls help and command line interface.

   python update_po.py -p

      Generates a new template/catalog (gramps.pot).

   python update_po.py -m de.po

      Merges 'de.po' file with 'gramps.pot'.

   python update_po.py -k de.po

      Checks 'de.po' file, tests to compile and generates a textual resume.
"""

import ast
import html
import json
import os
import re
import shutil
import subprocess
import sys
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

PO = Path(__file__).resolve().parent
ROOT = PO.parent
KEYWORDS = (
    "_",
    "_:1,2c",
    "_T_",
    "_T_:1,2c",
    "trans_text",
    "trans_text:1,2c",
    "ngettext",
    "sgettext",
)
PROPERTY = re.compile(
    r"""translatable\s*=\s*["'](?:yes|true|1)["'][^>]*>([^<]+)<""", re.I
)


def tool(name: str) -> str:
    """Resolve gettext on PATH or in the legacy Windows installation."""
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32":
        base = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        candidate = Path(base, "gettext", "bin", name + ".exe")
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError(f"Install GNU gettext and put {name} on PATH.")


def manifest(name: str) -> set[str]:
    """Read repository-relative paths with consistent separators."""
    lines = (PO / name).read_text(encoding="utf-8").splitlines()
    return {
        line.strip()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    }


def translation_sources() -> list[str]:
    """Include registered sources and unclassified native files, never skips."""
    included = manifest("POTFILES.in")
    skipped = manifest("POTFILES.skip")
    if included & skipped:
        raise ValueError(
            f"Conflicting translation entries: {sorted(included & skipped)}"
        )
    for folder, subdirs, names in os.walk(ROOT / "gramps"):
        subdirs[:] = [
            name
            for name in subdirs
            if not name.startswith(".") and name not in {"po", "locale", "__pycache__"}
        ]
        for name in names:
            source = Path(folder, name)
            if source.suffix in {".py", ".glade", ".ui"} and not source.is_symlink():
                included.add(source.relative_to(ROOT).as_posix())
    result = []
    for name in sorted(included - skipped):
        source = ROOT / name
        if (
            not source.is_file()
            or not source.resolve().is_relative_to(ROOT)
            or "\n" in name
        ):
            raise ValueError(f"Invalid translation source: {name}")
        result.append("../" + name)
    return result


def xml_fragments(sources: list[str]) -> str:
    """Collect literal GTK labels in Python without importing application code."""
    messages = []
    for name in sources:
        source = (PO / name).read_text(encoding="utf-8-sig")
        if "translatable" not in source:
            continue
        tree = ast.parse(source, filename=name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            for value in PROPERTY.findall(node.value):
                if (
                    not value.strip()
                    or "%s" in value
                    or (value.startswith("{") and value.endswith("}"))
                ):
                    continue
                label = json.dumps(html.unescape(value), ensure_ascii=False)
                messages.append(f'#: {name}:{node.lineno}\nmsgid {label}\nmsgstr ""\n')
    return "\n".join(messages)


def retrieve(*, python: bool, glade: bool, xml: bool, destination: Path) -> None:
    """Replace the catalogue only after all requested extraction passes succeed."""
    sources = translation_sources()
    executable = tool("xgettext")
    with TemporaryDirectory(dir=destination.parent) as folder:
        staged = Path(folder, "gramps.pot")
        if not python and destination.exists():
            shutil.copyfile(destination, staged)

        def extract(*options: str, content: str | None = None) -> None:
            """Run a checked extractor without a shell, including Windows paths."""
            command = [
                executable,
                "-F",
                "--from-code=UTF-8",
                "--force-po",
                "-o",
                Path(os.path.relpath(staged, PO)).as_posix(),
            ]
            if staged.is_file():
                command.append("-j")
            subprocess.run(
                [*command, *options],
                input=content.encode("utf-8") if content is not None else None,
                cwd=PO,
                env={**os.environ, "GETTEXTDATADIR": "."},
                check=True,
            )

        if python:
            files = [name for name in sources if name.endswith((".py", ".py.in"))]
            extract(
                "--add-comments=Translators",
                "-d",
                "gramps",
                "-L",
                "Python",
                "--files-from=-",
                "--debug",
                *(f"--keyword={key}" for key in KEYWORDS),
                content="\n".join(files) + "\n",
            )
            fragments = xml_fragments(files)
            if fragments:
                extract(
                    "-L",
                    "PO",
                    "-",
                    content='msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
                    + fragments,
                )
        if glade:
            forms = [name for name in sources if name.endswith((".glade", ".ui"))]
            extract(
                "--add-comments",
                "--its=its/gramps-gtk.its",
                "--files-from=-",
                content="\n".join(forms) + "\n",
            )
        if xml:
            for name in sources:
                if name.endswith((".xml", ".xml.in", ".desktop.in")):
                    extract(name)
        if not staged.is_file() or not staged.stat().st_size:
            raise ValueError("No translation catalogue was generated.")
        staged.replace(destination)


def main() -> None:
    """Run the requested translation tasks from any working directory."""
    languages = sorted(path.name for path in PO.glob("*.po") if path.is_file())
    parser = ArgumentParser(description="Extract and maintain Gramps translations.")
    parser.add_argument(
        "-t", "--test", action="store_true", help="check gettext and Python versions"
    )
    parser.add_argument("-x", "--xml", action="store_true", help="extract XML messages")
    parser.add_argument(
        "-g", "--glade", action="store_true", help="extract GTK messages"
    )
    parser.add_argument(
        "-c", "--clean", action="store_true", help="remove legacy extraction lists"
    )
    parser.add_argument(
        "-p", "--pot", action="store_true", help="rebuild the catalogue"
    )
    parser.add_argument(
        "-m", dest="merge", choices=[*languages, "all"], help="merge with the catalogue"
    )
    parser.add_argument(
        "-k", dest="check", choices=[*languages, "all"], help="check translations"
    )
    parser.add_argument(
        "-u", dest="untranslated", choices=languages, help="list untranslated messages"
    )
    parser.add_argument(
        "-f", dest="fuzzy", choices=languages, help="list fuzzy messages"
    )
    args = parser.parse_args()
    if args.test or not any(vars(args).values()):
        for name in ("msgmerge", "msgfmt", "msgattrib", "xgettext"):
            subprocess.run([tool(name), "-V"], check=True)
        subprocess.run([sys.executable, "-V"], check=True)
    if args.pot or args.xml or args.glade:
        retrieve(
            python=args.pot,
            glade=args.glade or args.pot,
            xml=args.xml or args.pot,
            destination=PO / "gramps.pot",
        )
    if args.clean:
        for name in ("fragments.pot", "python.txt", "glade.txt", "tmpfiles"):
            (PO / name).unlink(missing_ok=True)
    for language in languages:
        if args.merge in (language, "all"):
            subprocess.run(
                [tool("msgmerge"), "-U", "--", language, "gramps.pot"],
                cwd=PO,
                check=True,
            )
        if args.check in (language, "all"):
            summary = (PO / language).with_suffix(".txt")
            with summary.open("w", encoding="utf-8") as output:
                subprocess.run(
                    [sys.executable, "check_po", "-s", language],
                    stdout=output,
                    cwd=PO,
                    check=True,
                )
            subprocess.run(
                [tool("msgfmt"), "-c", "-v", "-o", "-", "--", language],
                cwd=PO,
                stdout=subprocess.DEVNULL,
                check=True,
            )
    if args.untranslated:
        subprocess.run(
            [tool("msgattrib"), "--untranslated", "--", args.untranslated],
            cwd=PO,
            check=True,
        )
    if args.fuzzy:
        subprocess.run(
            [tool("msgattrib"), "--only-fuzzy", "--no-obsolete", "--", args.fuzzy],
            cwd=PO,
            check=True,
        )


if __name__ == "__main__":
    main()
