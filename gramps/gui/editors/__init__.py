#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2011       Tim G L Lyons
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
# gui/editors/__init__.py

from .editaddress import EditAddress as EditAddress
from .editattribute import (
    EditAttribute as EditAttribute,
    EditSrcAttribute as EditSrcAttribute,
)
from .editchildref import EditChildRef
from .editcitation import EditCitation as EditCitation
from .editdate import EditDate as EditDate
from .editevent import EditEvent as EditEvent
from .editeventref import EditEventRef as EditEventRef
from .editfamily import EditFamily as EditFamily
from .editldsord import EditLdsOrd as EditLdsOrd, EditFamilyLdsOrd as EditFamilyLdsOrd
from .editlocation import EditLocation as EditLocation
from .editmedia import EditMedia as EditMedia
from .editmediaref import EditMediaRef as EditMediaRef
from .editname import EditName as EditName
from .editnote import EditNote as EditNote
from .editperson import EditPerson as EditPerson
from .editpersonref import EditPersonRef as EditPersonRef
from .editplace import EditPlace as EditPlace
from .editplacename import EditPlaceName as EditPlaceName
from .editplaceref import EditPlaceRef as EditPlaceRef
from .editrepository import EditRepository as EditRepository
from .editreporef import EditRepoRef as EditRepoRef
from .editsource import EditSource as EditSource
from .edittaglist import EditTagList as EditTagList
from .editurl import EditUrl as EditUrl
from .editlink import EditLink
from .filtereditor import FilterEditor as FilterEditor, EditFilter as EditFilter
from .editdnatest import EditDNATest as EditDNATest
from .editdnamatch import EditDNAMatch as EditDNAMatch
from .editdnasegment import EditDNASegment as EditDNASegment
from .editsharedancestor import EditSharedAncestor as EditSharedAncestor
from .editpredictedrelationship import (
    EditPredictedRelationship as EditPredictedRelationship,
)
from gramps.gen.lib import (
    Person,
    Family,
    Event,
    Place,
    Repository,
    Source,
    Citation,
    Media,
    Note,
    DNATest,
    DNAMatch,
)

# Map from gramps.gen.lib name to Editor:
EDITORS = {
    "Person": EditPerson,
    "Event": EditEvent,
    "Family": EditFamily,
    "Media": EditMedia,
    "Source": EditSource,
    "Citation": EditCitation,
    "Place": EditPlace,
    "Repository": EditRepository,
    "Note": EditNote,
    "DNATest": EditDNATest,
    "DNAMatch": EditDNAMatch,
}

CLASSES = {
    "Person": Person,
    "Event": Event,
    "Family": Family,
    "Media": Media,
    "Source": Source,
    "Citation": Citation,
    "Place": Place,
    "Repository": Repository,
    "Note": Note,
    "DNATest": DNATest,
    "DNAMatch": DNAMatch,
}


def EditObject(
    dbstate, uistate, track, obj_class, prop=None, value=None, callback=None
):
    """
    Generic Object Editor.
    obj_class is Person, Source, Repository, etc.
    prop is 'handle', 'gramps_id', or None (for new object)
    value is string handle, string gramps_id, or None (for new object)
    """
    import logging

    LOG = logging.getLogger(".Edit")
    if obj_class in EDITORS.keys():
        if value is None:
            obj = CLASSES[obj_class]()
            try:
                EDITORS[obj_class](dbstate, uistate, track, obj, callback=callback)
            except Exception as msg:
                LOG.warning(str(msg))
        elif prop in ("gramps_id", "handle"):
            obj = dbstate.db.method("get_%s_from_%s", obj_class, prop)(value)
            if obj:
                try:
                    EDITORS[obj_class](dbstate, uistate, track, obj, callback=callback)
                except Exception as msg:
                    LOG.warning(str(msg))
            else:
                LOG.warning("gramps://%s/%s/%s not found" % (obj_class, prop, value))
        else:
            LOG.warning(
                "unknown property to edit '%s'; "
                "should be 'gramps_id' or 'handle'" % prop
            )
    else:
        LOG.warning(
            "unknown object to edit '%s'; "
            "should be one of %s" % (obj_class, list(EDITORS.keys()))
        )
