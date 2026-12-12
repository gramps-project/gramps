# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2012       Doug Blank <doug.blank@gmail.com>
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
Find the latest git revision.
"""

import json
import os
import re
import subprocess
from pathlib import Path


def get_git_revision() -> str:
    """Identify this source checkout or portable build, never the launch folder."""
    source = Path(__file__).resolve().parents[2]
    portable = os.environ.get("GRAMPS_PORTABLE_ROOT")
    try:
        if portable and source == Path(portable).resolve() / "app":
            manifest = source.parent / "build-info.json"
            if manifest.is_symlink() or manifest.stat().st_size > 4 * 1024 * 1024:
                return ""
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("product") != "Gramps":
                return ""
            revision = data.get("git_commit")
            if isinstance(revision, str) and re.fullmatch("[0-9a-f]{12,40}", revision):
                return "-" + revision[:9]
            return ""
        if not (source / ".git").exists() or not (source / "Gramps.py").is_file():
            return ""
        result = subprocess.run(
            ["git", "rev-parse", "--short=9", "HEAD"],
            cwd=source,
            env={
                key: value
                for key, value in os.environ.items()
                if not key.startswith("GIT_")
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=3,
        )
        short = result.stdout.decode("ascii").strip()
        return "-" + short if re.fullmatch("[0-9a-f]{9,40}", short) else ""
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        return ""
