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
"""Run the native desktop using only its bundled source and isolated profile."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
import traceback
from typing import Any

ROOT = Path(os.environ["GRAMPS_PORTABLE_ROOT"])
RUNTIME = ROOT / "runtime"
PROFILE = ROOT / "profile"


# -------------------------------------------------------------------------
# FrozenExtensions
# -------------------------------------------------------------------------
class FrozenExtensions(importlib.abc.MetaPathFinder):
    """Resolve existing AIO extension modules flattened into the runtime folder."""

    def find_spec(
        self,
        fullname: str,
        path: Any = None,
        target: Any = None,
    ) -> Any:
        """Load a binary only from this package's runtime."""
        for suffix in importlib.machinery.EXTENSION_SUFFIXES:
            candidate = RUNTIME / "lib" / (fullname + suffix)
            if candidate.is_file():
                loader = importlib.machinery.ExtensionFileLoader(
                    fullname, str(candidate)
                )
                return importlib.util.spec_from_file_location(
                    fullname, str(candidate), loader=loader
                )
        return None


def run() -> None:
    """Enter the normal application with a fresh, user-owned portable profile."""
    PROFILE.mkdir(exist_ok=True)
    for name in ("backups", "trees"):
        (PROFILE / name).mkdir(exist_ok=True)
    sys.stdout = (PROFILE / "desktop.log").open("a", encoding="utf-8", buffering=1)
    sys.stderr = sys.stdout
    sys.dont_write_bytecode = True
    os.environ.update(
        {
            "GRAMPSHOME": str(PROFILE),
            "USERPROFILE": str(PROFILE),
            "APPDATA": str(PROFILE / "AppData/Roaming"),
            "LOCALAPPDATA": str(PROFILE / "AppData/Local"),
            "GRAMPS_RESOURCES": str(ROOT / "share"),
            "GI_TYPELIB_PATH": str(RUNTIME / "lib/girepository-1.0"),
            "GSETTINGS_SCHEMA_DIR": str(ROOT / "share/glib-2.0/schemas"),
            "GTK_DATA_PREFIX": str(ROOT),
            "XDG_DATA_DIRS": str(ROOT / "share"),
            "GRAMPS_DESKTOP_RUNTIME": str(PROFILE / "bridge"),
            "SSL_CERT_FILE": str(RUNTIME / "etc/ssl/cert.pem"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "DBUS_SESSION_BUS_ADDRESS": "disabled:",
        }
    )
    sys.meta_path.insert(0, FrozenExtensions())
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gio
        from gramps.gen.config import config
        from gramps.gui import grampsgui

        # -------------------------------------------------------------
        # PortableApplication
        # -------------------------------------------------------------
        class PortableApplication(grampsgui.GrampsApplication):
            """Keep this desktop independent of other installed application windows."""

            def __init__(self, errors: Any, argparser: Any) -> None:
                """Use a distinct non-unique application instance."""
                super().__init__(errors, argparser)
                self.set_application_id("org.gramps_project.Gramps")
                self.set_flags(self.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)

        grampsgui.GrampsApplication = PortableApplication
        config.set("database.path", str(PROFILE / "trees"))
        config.set("database.backup-path", str(PROFILE / "backups"))
        first_start = PROFILE / "desktop-initialised"
        if not first_start.exists():
            for key, value in (
                ("interface.modern-workspace", True),
                ("interface.workspace-palette", 1),
                ("interface.workspace-text-scale", 125),
                ("interface.main-window-width", 1586),
                ("interface.main-window-height", 990),
                ("behavior.autoload", False),
                ("behavior.check-for-addon-updates", 0),
                ("behavior.translator-needed", False),
                ("behavior.use-tips", False),
                ("preferences.use-last-view", True),
                ("preferences.last-view", "dashboardview"),
                ("familysearch.enable", False),
            ):
                config.set(key, value)
            config.register("interface.favorite-menu", "")
            config.set("interface.favorite-menu", "researchsidebar")
            config.save()
            first_start.write_text("1\n", encoding="utf-8")
        arguments = json.loads(os.environ.get("GRAMPS_PORTABLE_ARGUMENTS", "[]"))
        sys.argv = [str(ROOT / "app/Gramps.py"), *arguments]
        from gramps.grampsapp import run as run_application

        errors = run_application()
        if errors and isinstance(errors, list):
            raise RuntimeError(str(errors))
    except SystemExit as status:
        if status.code not in (None, 0):
            sys.stderr.flush()
            raise
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        raise


run()
