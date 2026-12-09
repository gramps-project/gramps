#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 Benny Malengier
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
from gramps.gen.plug._pluginreg import newplugin, STABLE, IMPORT
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

MODULE_VERSION = "6.1"

# ------------------------------------------------------------------------
#
# Comma _Separated Values Spreadsheet (CSV)
#
# ------------------------------------------------------------------------

_mime_type = "text/x-comma-separated-values"  # CSV Document
_mime_type_rfc_4180 = "text/csv"  # CSV Document   See rfc4180 for mime type
plg = newplugin()
plg.id = "im_csv"
plg.name = _("Comma Separated Values Spreadsheet (CSV)")
plg.description = _("Import data from CSV files")
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importcsv.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.import_analyser = "analyse_import"
plg.extension = "csv"

# ------------------------------------------------------------------------
#
# GEDCOM
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_ged"
plg.name = _("GEDCOM")
plg.description = _(
    "GEDCOM is used to transfer data between genealogy programs. "
    "Most genealogy software will accept a GEDCOM file as input."
)
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importgedcom.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.import_analyser = "analyse_import"
plg.extension = "ged"

# ------------------------------------------------------------------------
#
# Geneweb
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_geneweb"
plg.name = _("GeneWeb")
plg.description = _("Import data from GeneWeb files")
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importgeneweb.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.import_analyser = "analyse_import"
plg.extension = "gw"

# ------------------------------------------------------------------------
#
# Gramps package (portable XML)
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_gpkg"
plg.name = _("native media package (portable XML)")
plg.description = _(
    "Import data from a native media package (an archived XML "
    "Family Tree together with the media object files)."
)
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importgpkg.py"
plg.ptype = IMPORT
plg.import_function = "impData"
plg.import_analyser = "analyse_import"
plg.extension = "gpkg"

# ------------------------------------------------------------------------
#
# Gramps XML database
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_gramps"
plg.name = _("native XML (.gramps) Family Tree")
plg.description = _(
    "The native XML (.gramps) format is a text "
    "version of a Family Tree. It is "
    "read-write compatible with the "
    "present Gramps database format."
)
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importxml.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.extension = "gramps"
plg.import_analyser = "analyse_import"

# ------------------------------------------------------------------------
#
# GRDB database
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_grdb"
plg.name = _("Gramps 2.x database")
plg.description = _("Import data from Gramps 2.x database files")
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importgrdb.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.extension = "grdb"
plg.import_analysis_unavailable_reason = _(
    "This version of Gramps cannot import GRDB files directly. Choose Import to "
    "view guidance on converting the database to native XML (.gramps) using an older "
    "Gramps version. No records will be imported."
)

# ------------------------------------------------------------------------
#
# Pro-Gen Files
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_progen"
plg.name = _("Pro-Gen")
plg.description = _("Import data from Pro-Gen files")
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importprogen.py"
plg.ptype = IMPORT
plg.import_function = "_importData"
plg.extension = "def"
plg.import_analysis_unavailable_reason = _(
    "Pro-Gen requires companion files and mapping and import options chosen in "
    "the next step. The selected file alone cannot be assessed. Records, "
    "unsupported content, duplicate candidates, media availability and privacy "
    "cannot be confirmed."
)

# ------------------------------------------------------------------------
#
# vCard
#
# ------------------------------------------------------------------------

plg = newplugin()
plg.id = "im_vcard"
plg.name = _("vCard")
plg.description = _("Import data from vCard files")
plg.version = "1.0"
plg.gramps_target_version = MODULE_VERSION
plg.status = STABLE
plg.fname = "importvcard.py"
plg.ptype = IMPORT
plg.import_function = "importData"
plg.import_analyser = "analyse_import"
plg.extension = "vcf"
