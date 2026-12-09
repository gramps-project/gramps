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
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""Retained native add-on readings independent of live registry replacements."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import copy
from dataclasses import dataclass
import logging
import os
import traceback
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.plug._pluginreg import PluginData, PluginRegistrationIssue

_ = glocale.translation.gettext


def plugin_identity(plugin: PluginData) -> tuple[Any, ...]:
    """Capture the existing registration's typed version and full source identity."""
    return tuple(
        getattr(plugin, field, None)
        for field in (
            "id",
            "ptype",
            "version",
            "fpath",
            "fname",
            "directory",
        )
    )


def plugin_fields(plugin: PluginData | None) -> tuple[tuple[str, str], ...]:
    """Copy complete descriptive metadata without loading code or truncating it."""
    if plugin is None:
        return ()
    fields = (
        (_("Plugin name"), "name"),
        (_("Plugin ID"), "id"),
        (_("Type"), "ptype"),
        (_("Description"), "description"),
        (_("Version"), "version"),
        (_("Authors"), "authors"),
        (_("Email"), "authors_email"),
        (_("Filename"), "fname"),
        (_("Location"), "fpath"),
        (_("Registration directory"), "directory"),
        (_("Required Python modules"), "requires_mod"),
        (_("Required GTK modules"), "requires_gi"),
        (_("Required programs"), "requires_exe"),
        (_("Required plugins"), "depends_on"),
    )
    return tuple((label, str(getattr(plugin, field, ""))) for label, field in fields)


# -------------------------------------------------------------------------
# PluginDiagnostic
# -------------------------------------------------------------------------
@dataclass(frozen=True, eq=False)
class PluginDiagnostic:
    """A complete local reading with exact registration and diagnostic occurrence."""

    key: tuple[Any, ...]
    kind: str
    name: str
    filename: str
    message: str
    fields: tuple[tuple[str, str], ...]
    details: str
    plugin: PluginData | None
    signature: tuple[Any, ...]
    record: logging.LogRecord
    exception_metadata: tuple[str, tuple[tuple[str, int], ...]] | None

    @classmethod
    def capture(
        cls,
        kind: str,
        filename: str,
        plugin: PluginData | None,
        message: str = "",
        failure: tuple[Any, Any, Any] | None = None,
        occurrence: object = None,
        ordinal: int = 0,
    ) -> "PluginDiagnostic":
        """Freeze original local text and structured report metadata in one reading."""
        signature = plugin_identity(plugin) if plugin is not None else ()
        name = str(plugin.name) if plugin is not None else filename
        fields = plugin_fields(plugin)
        source = (
            os.path.join(plugin.fpath or "", plugin.fname or "") if plugin else filename
        )
        key = (
            kind,
            os.path.normcase(os.path.abspath(source)),
            id(plugin),
            id(occurrence),
            ordinal,
        )
        parts = [_("Diagnostic kind: %s") % kind, _("File: %s") % filename]
        parts.extend(label + ": " + value for label, value in fields)
        if message:
            parts.extend(("", message))
        if failure is not None:
            parts.extend(("", "".join(traceback.format_exception(*failure))))
        exception_metadata = None
        if failure is not None:
            sites = []
            trace = failure[2]
            while trace is not None:
                sites.append(
                    (str(trace.tb_frame.f_code.co_filename), int(trace.tb_lineno))
                )
                trace = trace.tb_next
            exception_metadata = (
                str(getattr(failure[0], "__name__", "Exception")),
                tuple(sites),
            )
        if plugin is not None and plugin_identity(plugin) != signature:
            raise ValueError(_("The add-on registration changed during this reading."))
        severity = (
            logging.ERROR
            if failure
            else (logging.INFO if kind in ("registered", "loaded") else logging.WARNING)
        )
        record = logging.LogRecord(
            "gramps.gui.plug",
            severity,
            __file__,
            0,
            "",
            (),
            None,
        )
        return cls(
            key,
            kind,
            name,
            filename,
            message,
            fields,
            "\n".join(parts),
            plugin,
            signature,
            record,
            exception_metadata,
        )

    @classmethod
    def registration(cls, issue: PluginRegistrationIssue) -> "PluginDiagnostic":
        """Retain a rejected registration independently of the accepted same-ID code."""
        return cls.capture(
            issue.code,
            issue.path,
            issue.plugin,
            issue.message,
            occurrence=issue,
        )

    def current_plugin(self, registry: Any) -> PluginData | None:
        """Require the original object and source signature before an expert action."""
        plugin = self.plugin
        if (
            plugin is not None
            and registry.get_plugin(self.signature[0]) is plugin
            and plugin_identity(plugin) == self.signature
        ):
            return plugin
        return None

    def get_record(self) -> logging.LogRecord:
        """Provide detached structured input to the existing privacy-safe report UI."""
        return copy(self.record)

    def get_formatted_log(self) -> str:
        """Return complete captured local text without formatting live record values."""
        return self.details

    def get_exception_metadata(self) -> tuple[str, tuple[tuple[str, int], ...]] | None:
        """Return frozen exception type and call sites without traceback frames."""
        return self.exception_metadata
