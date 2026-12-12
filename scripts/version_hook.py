#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2025      Nick Hall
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

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
import ast
from pathlib import Path
from typing import Any

from hatchling.metadata.plugin.interface import MetadataHookInterface


# ------------------------------------------------------------------------
#
# GrampsMetaDataHook class
#
# ------------------------------------------------------------------------
class GrampsMetaDataHook(MetadataHookInterface):
    def update(self, metadata: dict[str, Any]) -> None:
        """Read release literals without executing application code in the build."""
        version_file = Path(self.root, "gramps", "version.py")
        literals = {}
        for statement in ast.parse(version_file.read_text(encoding="utf-8")).body:
            if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
                continue
            target = statement.targets[0]
            if isinstance(target, ast.Name) and target.id in (
                "VERSION_TUPLE",
                "VERSION_QUALIFIER",
            ):
                literals[target.id] = ast.literal_eval(statement.value)
        parts = literals["VERSION_TUPLE"]
        qualifier = literals["VERSION_QUALIFIER"]
        if (
            not isinstance(parts, tuple)
            or len(parts) != 3
            or not all(type(part) is int and part >= 0 for part in parts)
            or not isinstance(qualifier, str)
        ):
            raise ValueError("Invalid desktop release version")
        metadata["version"] = (".".join(map(str, parts)) + qualifier).replace("-", ".")
