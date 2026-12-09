#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2010 Nick Hall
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
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

MODULE_VERSION = "6.1"

register(
    SIDEBAR,
    id="researchsidebar",
    name=_("Research Sidebar"),
    description=_("Research navigation retaining all native and add-on views"),
    version="1.0",
    gramps_target_version=MODULE_VERSION,
    status=STABLE,
    fname="researchsidebar.py",
    authors=["The Gramps project"],
    authors_email=["https://gramps-project.org"],
    sidebarclass="ResearchSidebar",
    menu_label=_("Research"),
    order=END,
)

# ------------------------------------------------------------------------
#
# Register default sidebars
#
# ------------------------------------------------------------------------

register(
    SIDEBAR,
    id="categorysidebar",
    name=_("Category Sidebar"),
    description=_("A sidebar to allow the selection of view categories"),
    version="1.0",
    gramps_target_version=MODULE_VERSION,
    status=STABLE,
    fname="categorysidebar.py",
    authors=["Nick Hall"],
    authors_email=["nick__hall@hotmail.com"],
    sidebarclass="CategorySidebar",
    menu_label=_("Category"),
    order=START,
)

register(
    SIDEBAR,
    id="dropdownsidebar",
    name=_("Drop-down Sidebar"),
    description=_("Selection of categories and views from drop-down lists"),
    version="1.0",
    gramps_target_version=MODULE_VERSION,
    status=STABLE,
    fname="dropdownsidebar.py",
    authors=["Nick Hall"],
    authors_email=["nick__hall@hotmail.com"],
    sidebarclass="DropdownSidebar",
    menu_label=_("Drop-Down"),
    order=END,
)

register(
    SIDEBAR,
    id="expandersidebar",
    name=_("Expander Sidebar"),
    description=_("Selection of views from lists with expanders"),
    version="1.0",
    gramps_target_version=MODULE_VERSION,
    status=STABLE,
    fname="expandersidebar.py",
    authors=["Nick Hall"],
    authors_email=["nick__hall@hotmail.com"],
    sidebarclass="ExpanderSidebar",
    menu_label=_("Expander"),
    order=END,
)

register(
    SIDEBAR,
    id="favoritessidebar",
    name=_("Favorites Sidebar"),
    description=_("Selection of views from a views selector"),
    version="1.0",
    gramps_target_version=MODULE_VERSION,
    status=STABLE,
    fname="favoritessidebar.py",
    authors=["Serge Noiraud"],
    authors_email=["serge.noiraud@free.fr"],
    sidebarclass="FavoritesSidebar",
    menu_label=_("Favorites"),
    order=END,
)
