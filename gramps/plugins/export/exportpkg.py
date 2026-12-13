#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2008  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2008       Gary Burton
# Copyright (C) 2008       Robert Cheramy <robert@cheramy.net>
# Copyright (C) 2010       Jakim Friant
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

"Export to Gramps package"

# -------------------------------------------------------------------------
#
# standard python modules
#
# -------------------------------------------------------------------------
import time
import os
import re
import sys
import tarfile
import tempfile
from typing import Any
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# ------------------------------------------------------------------------
#
# Set up logging
#
# ------------------------------------------------------------------------
import logging

log = logging.getLogger(".WritePkg")

# -------------------------------------------------------------------------
#
# GNOME/GTK modules
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gui.plug.export import WriterOptionBox
from gramps.gen.db.base import DbReadBase
from gramps.plugins.export.exportxml import (
    MediaPathProxy,
    XmlWriter,
    staged_native_file,
)
from gramps.gen.utils.file import media_path_full
from gramps.gen.constfunc import win
from gramps.gen.types import MediaHandle


# -------------------------------------------------------------------------
#
# writeData
#
# -------------------------------------------------------------------------
def writeData(
    database: DbReadBase,
    filename: str,
    user: Any,
    option_box: WriterOptionBox | None = None,
) -> bool:
    """Export the selection without rotating a prior backup on failure."""
    if option_box:
        option_box.parse_options()
        database = option_box.get_filtered_database(database)

    writer = PackageWriter(database, filename, user)
    return writer.export(backup=True)


def fix_mtime(tarinfo: tarfile.TarInfo) -> tarfile.TarInfo:
    """this fixes a bug in the python tarfile GNU_FORMAT where if mtime has
    a fractional component, it fails."""
    tarinfo.mtime = int(tarinfo.mtime)
    return tarinfo


# -------------------------------------------------------------------------
#
# PackageWriter
#
# -------------------------------------------------------------------------
class PackageWriter:
    def __init__(self, database: DbReadBase, filename: str, user: Any) -> None:
        """Keep the selected tree and destination until export."""
        self.db = database
        self.user = user
        self.filename = filename

    def export(self, *, backup: bool = False) -> bool:
        """Publish only after the archive and its native XML have closed cleanly."""
        try:
            paths: dict[MediaHandle, str] = {}
            proxy = MediaPathProxy(self.db, paths)
            with (
                staged_native_file(self.filename, backup) as staged,
                tarfile.open(staged, "w:gz", dereference=True) as archive,
            ):
                # Write media files first, since the database may be modified
                # during the process (i.e. when removing object)
                handles = self.db.get_media_handles(sort_handles=True)
                for indx, m_id in enumerate(handles):
                    self.user.callback(indx * 100 / len(handles))
                    mobject = self.db.get_media_from_handle(m_id)
                    filename = media_path_full(self.db, mobject.get_path())
                    # Keep unavailable files linked to their original location;
                    # included media always receive confined, portable names.
                    paths[m_id] = filename
                    if os.path.isfile(filename) and os.access(filename, os.R_OK):
                        suffix = os.path.splitext(filename)[1].lower()
                        if not re.fullmatch(r"\.[a-z0-9]{1,16}", suffix):
                            suffix = ".bin"
                        archname = "media/%06d%s" % (indx + 1, suffix)
                        paths[m_id] = archname
                        archive.add(filename, archname, filter=fix_mtime)

                # Write XML now
                with tempfile.SpooledTemporaryFile(max_size=8 << 20) as output:
                    writer = XmlWriter(proxy, self.user, 0)
                    writer.write_handle(output)
                    tarinfo = tarfile.TarInfo("data.gramps")
                    tarinfo.size = output.tell()
                    tarinfo.mtime = time.time()
                    if sys.platform != "win32" and not win():
                        tarinfo.uid = os.getuid()
                        tarinfo.gid = os.getgid()
                    output.seek(0)
                    archive.addfile(tarinfo, output)

                return True
        except (OSError, tarfile.TarError) as msg:
            log.warning(str(msg))
            self.user.notify_error(_("Failure writing %s") % self.filename, str(msg))
            return False
