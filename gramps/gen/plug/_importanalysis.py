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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <https://www.gnu.org/licenses/>.
#
"""Database-independent contracts for optional importer analysis."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import BinaryIO, Protocol


# ------------------------------------------------------------
#
# ImportAnalysisStatus
#
# ------------------------------------------------------------
class ImportAnalysisStatus(Enum):
    """State whether one analysis category was completed or assessed."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    NOT_ASSESSED = "not_assessed"


# ------------------------------------------------------------
#
# ImportAnalysisCategory
#
# ------------------------------------------------------------
@dataclass(frozen=True)
class ImportAnalysisCategory:
    """Describe findings and the scope actually examined for one category."""

    status: ImportAnalysisStatus
    summary: str
    scope: str = ""
    reason: str = ""
    findings: tuple[str, ...] = ()
    section_numbers: tuple[int, ...] = ()


# ------------------------------------------------------------
#
# ImportAnalysis
#
# ------------------------------------------------------------
@dataclass(frozen=True)
class ImportAnalysis:
    """Return independently stated results from a non-mutating file scan."""

    format_version: str | None
    categories: dict[str, ImportAnalysisCategory] = field(default_factory=dict)


# ------------------------------------------------------------
#
# ImportAnalysisLimits
#
# ------------------------------------------------------------
@dataclass(frozen=True)
class ImportAnalysisLimits:
    """Bound input and parser work for import-review analyzers."""

    source_bytes: int = 16 * 1024 * 1024
    decompressed_bytes: int = 16 * 1024 * 1024
    chunk_bytes: int = 64 * 1024
    max_depth: int = 64
    max_records: int = 100_000
    max_elements: int = 1_000_000
    max_findings: int = 50
    max_finding_length: int = 256
    deadline_seconds: float = 5.0


# ------------------------------------------------------------
#
# ImportAnalyzer
#
# ------------------------------------------------------------
class ImportAnalyzer(Protocol):
    """Analyze a read-only stream without a database or importer user object."""

    def __call__(
        self,
        source: BinaryIO,
        *,
        limits: ImportAnalysisLimits,
        cancelled: Callable[[], bool],
    ) -> ImportAnalysis:
        """Return scoped findings without changing the stream's source file."""
