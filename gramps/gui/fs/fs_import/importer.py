#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2025-2026  Gabriel Rios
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

"""Native bulk retrieval and reviewed import orchestration."""

from __future__ import annotations

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
import logging
from typing import Any

# -------------------------------------------------------------------------
# GTK/Gnome modules
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen.fs import tree
from gramps.gen.fs.fs_import.sources import fetch_source_dates
from gramps.gen.fs.fs_import.importer import (
    FSToGrampsImporter as CoreFSToGrampsImporter,
)
from gramps.gui.dialog import WarningDialog
from gramps.gui.utils import ProgressMeter
from gramps.gui.fs.bulk import BulkImport
from gramps.gui.fs.relatives import RelativeReviewDialog
from gramps.gui.fs.person.fsg_sync import FSG_Sync

_ = glocale.translation.gettext
LOG = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# FSToGrampsImporter
# -------------------------------------------------------------------------
class FSToGrampsImporter(CoreFSToGrampsImporter):
    """Keep legacy options while requiring explicit review before local writes."""

    fs_TreeImp: Any = None

    def import_tree(self, caller: Any, FSFTID: str) -> bool:
        """Return success only after one reviewed transaction actually applies."""
        self.FS_ID = FSFTID.strip()
        self.dbstate = caller.dbstate
        database = caller.dbstate.db
        active_handle = caller.uistate.get_active("Person")
        progress = None
        dialog = None
        self.added_person = False
        self.fs_TreeImp = None
        try:
            if not self.FS_ID:
                raise ValidationError(_("Choose a starting FamilySearch person."))
            if database.transaction is not None:
                raise ValidationError(_("Finish the open edit before importing."))
            if not FSG_Sync.ensure_session(caller, self.verbosity):
                raise ValidationError(_("Not connected to FamilySearch"))
            if caller.dbstate.db is not database:
                raise ValidationError(_("The tree changed. Reopen the import."))
            plan = BulkImport(caller.dbstate, None, tree._fs_session, fsid=self.FS_ID)
            progress = ProgressMeter(
                _("FamilySearch Import"),
                _("Retrieving records for review"),
                parent=caller.uistate.window,
                can_cancel=True,
            )
            progress.set_pass(
                _("Retrieving records for review"), mode=ProgressMeter.MODE_ACTIVITY
            )
            caller.uistate.set_busy_cursor(True)

            def check_progress(message: str) -> None:
                """Process native cancellation and lifecycle changes between requests."""
                assert progress is not None
                progress.set_header(message)
                progress.step()
                plan.validate()
                if progress.get_cancelled():
                    raise InterruptedError

            def fetch(path: str) -> dict[str, Any]:
                """Use only the captured session and reject failed retrieval."""
                check_progress(_("Retrieving records for review"))
                payload = plan.session.get_jsonurl(path)
                check_progress(_("Retrieving records for review"))
                if not isinstance(payload, dict):
                    raise ValidationError(
                        _("FamilySearch did not return the requested records.")
                    )
                return payload

            def enrich_sources(source_tree: Any) -> None:
                """Retain legacy record dates and collection metadata before review."""
                fetch_source_dates(source_tree, progress_callback=check_progress)
                check_progress(_("Source details retrieved"))

            plan.prepare_batch(self, fetch, check_progress, enrich_sources)
            check_progress(_("Ready to review"))
            progress.close()
            progress = None
            caller.uistate.set_busy_cursor(False)
            self.fs_TreeImp = tree.Tree()
            self.fs_TreeImp.persons = set(plan.profiles.values())
            self.fs_TreeImp.relationships = {
                item.value for item in plan.relationships if item.kind == "couple"
            }
            self.fs_TreeImp.childAndParentsRelationships = {
                item.value for item in plan.relationships if item.kind == "child"
            }
            if self.verbosity:
                LOG.info(
                    "Prepared FamilySearch review: %d people, %d relationships",
                    len(plan.profiles),
                    len(plan.relationships),
                )
            dialog = RelativeReviewDialog(plan, caller.uistate.window)
            dialog.show_all()
            if dialog.run() != Gtk.ResponseType.OK:
                return False
            caller.uistate.set_busy_cursor(True)
            count = plan.apply()
            self.added_person = bool(count)
            if count and self.refresh_signals:
                database.request_rebuild()
            return bool(count)
        except InterruptedError:
            return False
        except Exception as error:
            WarningDialog(
                _("FamilySearch import was not applied."),
                str(error),
                parent=caller.uistate.window,
            )
            return False
        finally:
            if progress is not None:
                progress.close()
            if dialog is not None:
                dialog.destroy()
            caller.uistate.set_busy_cursor(False)
            if (
                caller.dbstate.db is database
                and database.is_open()
                and active_handle
                and database.has_person_handle(active_handle)
            ):
                caller.uistate.set_active(active_handle, "Person")
