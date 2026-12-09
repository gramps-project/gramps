# -*- python -*-
# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011-2016  Serge Noiraud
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
Geography for places
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import time
import operator
from collections import defaultdict
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

# -------------------------------------------------------------------------
#
# Gramps Modules
#
# -------------------------------------------------------------------------
from gi.repository import Gdk
from gi.repository import Gtk
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.lib import Date, EventType, Place
from gramps.gen.lib import PlaceType
from gramps.gen.config import config
from gramps.gen.display.place import displayer as _pd
from gramps.gen.utils.place import conv_lat_lon
from gramps.gen.types import PlaceHandle
from gramps.gui.placehistory import PlaceViewingDate, date_from_state
from gramps.gui.views.bookmarks import PlaceBookmarks
from gramps.plugins.lib.maps.geography import GeoGraphyView
from gramps.plugins.lib.maps import constants
from gramps.gui.utils import ProgressMeter

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
KEY_TAB = Gdk.KEY_Tab
_ = glocale.translation.gettext
_LOG = logging.getLogger("GeoGraphy.geoplaces")

_UI_DEF = [
    """
      <placeholder id="CommonGo">
      <section>
        <item>
          <attribute name="action">win.Back</attribute>
          <attribute name="label" translatable="yes">_Back</attribute>
        </item>
        <item>
          <attribute name="action">win.Forward</attribute>
          <attribute name="label" translatable="yes">_Forward</attribute>
        </item>
      </section>
      </placeholder>
""",
    """
      <section id='CommonEdit' groups='RW'>
        <item>
          <attribute name="action">win.PrintView</attribute>
          <attribute name="label" translatable="yes">Print...</attribute>
        </item>
      </section>
""",
    """
      <section id="AddEditBook">
        <item>
          <attribute name="action">win.AddBook</attribute>
          <attribute name="label" translatable="yes">_Add Bookmark</attribute>
        </item>
        <item>
          <attribute name="action">win.EditBook</attribute>
          <attribute name="label" translatable="no">%s...</attribute>
        </item>
      </section>
""" % _("Organize Bookmarks"),  # Following are the Toolbar items
    """
    <placeholder id='CommonNavigation'>
    <child groups='RO'>
      <object class="GtkToolButton">
        <property name="icon-name">go-previous</property>
        <property name="action-name">win.Back</property>
        <property name="tooltip_text" translatable="yes">"""
    """Go to the previous object in the history</property>
        <property name="label" translatable="yes">_Back</property>
        <property name="use-underline">True</property>
      </object>
      <packing>
        <property name="homogeneous">False</property>
      </packing>
    </child>
    <child groups='RO'>
      <object class="GtkToolButton">
        <property name="icon-name">go-next</property>
        <property name="action-name">win.Forward</property>
        <property name="tooltip_text" translatable="yes">"""
    """Go to the next object in the history</property>
        <property name="label" translatable="yes">_Forward</property>
        <property name="use-underline">True</property>
      </object>
      <packing>
        <property name="homogeneous">False</property>
      </packing>
    </child>
    </placeholder>
""",
    """
    <placeholder id='BarCommonEdit'>
    <child groups='RO'>
      <object class="GtkToolButton">
        <property name="icon-name">document-print</property>
        <property name="action-name">win.PrintView</property>
        <property name="tooltip_text" translatable="yes">"""
    """Print or save the Map</property>
        <property name="label" translatable="yes">Print...</property>
        <property name="use-underline">True</property>
      </object>
      <packing>
        <property name="homogeneous">False</property>
      </packing>
    </child>
    </placeholder>
    """,
]

# pylint: disable=no-member
# pylint: disable=maybe-no-member
# pylint: disable=unused-variable
# pylint: disable=unused-argument


# -------------------------------------------------------------------------
#
# GeoView
#
# -------------------------------------------------------------------------
class GeoPlaces(GeoGraphyView):
    """
    The view used to render places map.
    """

    CONFIGSETTINGS = (
        ("geography.path", constants.GEOGRAPHY_PATH),
        ("geography.zoom", 10),
        ("geography.zoom_when_center", 12),
        ("geography.show_cross", True),
        ("geography.lock", False),
        ("geography.center-lat", 0.0),
        ("geography.center-lon", 0.0),
        ("geography.map_service", constants.OPENSTREETMAP),
        ("geography.max_places", 5000),
        ("geography.use-keypad", True),
        ("geography.personal-map", ""),
        # specific to geoplaces :
        ("geography.color.unknown", "#008b00"),
        ("geography.color.custom", "#008b00"),
        ("geography.color.country", "#008b00"),
        ("geography.color.county", "#008b00"),
        ("geography.color.state", "#008b00"),
        ("geography.color.city", "#008b00"),
        ("geography.color.parish", "#008b00"),
        ("geography.color.locality", "#008b00"),
        ("geography.color.street", "#008b00"),
        ("geography.color.province", "#008b00"),
        ("geography.color.region", "#008b00"),
        ("geography.color.department", "#008b00"),
        ("geography.color.neighborhood", "#008b00"),
        ("geography.color.district", "#008b00"),
        ("geography.color.borough", "#008b00"),
        ("geography.color.municipality", "#008b00"),
        ("geography.color.town", "#008b00"),
        ("geography.color.village", "#008b00"),
        ("geography.color.hamlet", "#008b00"),
        ("geography.color.farm", "#008b00"),
        ("geography.color.building", "#008b00"),
        ("geography.color.number", "#008b00"),
    )

    def __init__(self, pdata, dbstate, uistate, nav_group=0):
        self.place_context_date: Date | None = None
        self.date_controls: PlaceViewingDate | None = None
        self._map_building = False
        self._map_database = dbstate.db
        self._map_build_database = dbstate.db
        self._map_scope: list[PlaceHandle] = []
        self._map_name_rows: list[tuple[list[Any], int, PlaceHandle]] = []
        self._restore_place_scope: list[PlaceHandle] | None = None
        self.window_name = _("Places map")
        GeoGraphyView.__init__(
            self, self.window_name, pdata, dbstate, uistate, PlaceBookmarks, nav_group
        )
        self.dbstate = dbstate
        self.uistate = uistate
        self.place_list = []
        self.place_without_coordinates = []
        self.minlat = self.maxlat = self.minlon = self.maxlon = 0.0
        self.minyear = 9999
        self.maxyear = 0
        self.nbplaces = 0
        self.nbmarkers = 0
        self.sort = []
        self.generic_filter = None
        self.additional_uis.append(self.additional_ui())
        self.no_show_places_in_status_bar = False
        self.show_all = False
        self.itemoption = None
        self.menu = None
        self.cal = config.get("preferences.calendar-format-report")
        self.plc_color = []
        self.plc_custom_color = defaultdict(set)

    def build_widget(self) -> Gtk.Widget | None:
        """Add explicit historical map naming beside the original map controls."""
        widget = super().build_widget()
        if widget is not None and config.get("interface.modern-workspace"):
            self.date_controls = PlaceViewingDate(
                self,
                self.map_context_available,
                self.apply_viewing_date,
                default_label=_(
                    "Map locations use native default names and display settings."
                ),
                dated_label=_(
                    "Map locations with historical names at %s. Native date matching uses "
                    "the date's start anchor and first applicable enclosure path; inspect "
                    "Hierarchy for alternatives. Coordinates and marker scope are unchanged."
                ),
            )
            self.vbox.pack_start(self.date_controls, False, False, 6)
            self.vbox.reorder_child(self.date_controls, 0)
            self.date_controls.show_all()
        return widget

    def map_context_available(self) -> bool:
        """Keep Apply tied to the current idle view and its original map database."""
        return bool(
            self.active
            and not self._map_building
            and self.dbstate.is_open()
            and self.dbstate.db is self._map_database
            and self.osm is not None
        )

    def apply_viewing_date(self, date: Date | None) -> str:
        """Replace only bound display labels, retaining markers, routes and viewport."""
        if not self.map_context_available():
            return _(
                "Open this map and wait for its places to finish loading before applying a viewing date."
            )
        database = self._map_database
        labels: dict[PlaceHandle, str] = {}
        updates = []
        for row, column, handle in self._map_name_rows:
            if handle not in labels:
                place = database.get_place_from_handle(handle)
                if place is None:
                    return _(
                        "A displayed place is no longer available. Refresh the map before applying the viewing date."
                    )
                labels[handle] = _pd.display(database, place, date=date)
            updates.append((row, column, labels[handle]))
        if database is not self.dbstate.db or not self.map_context_available():
            return _(
                "The map's family tree changed. Reopen the map before applying a viewing date."
            )
        for row, column, label in updates:
            row[column] = label
        self.place_context_date = deepcopy(date)
        if self.menu is not None and self.menu.get_mapped():
            self.menu.popdown()
        self.osm.queue_draw()
        return ""

    def capture_task_state(self) -> dict[str, Any]:
        """Keep exact displayed Place handles, date drafts and viewport tree-local."""
        state = super().capture_task_state()
        state["place_viewing_date"] = (
            self.date_controls.capture_state() if self.date_controls else {}
        )
        state["map_place_scope"] = list(self._map_scope)
        if self.osm is not None:
            state["map_viewport"] = (
                self.osm.props.latitude,
                self.osm.props.longitude,
                self.osm.props.zoom,
            )
        return state

    def restore_task_state(self, state: dict[str, Any]) -> None:
        """Rebuild the task's exact handle scope with its applied date and pending draft."""
        super().restore_task_state(state)
        if not self.dbstate.is_open() or self._map_building:
            return
        date_state = state.get("place_viewing_date", {})
        self.place_context_date = date_from_state(date_state.get("date"))
        if self.date_controls is not None:
            self.date_controls.restore_state(date_state)
        if "map_place_scope" in state:
            self._restore_place_scope = list(state["map_place_scope"])
            self._createmap(None)
        self.restore_task_position(state)

    def restore_task_position(self, state: dict[str, Any]) -> None:
        """Restore a pinned map viewport without changing provider or saved settings."""
        super().restore_task_position(state)
        viewport = state.get("map_viewport")
        if viewport is not None and self.map_context_available():
            self.osm.set_center_and_zoom(*viewport)

    def clear_view(self) -> None:
        """Discard historical context and handle bindings when the native tree closes."""
        self.place_context_date = None
        self._map_scope = []
        self._map_name_rows = []
        self._restore_place_scope = None
        if self.date_controls is not None:
            self.date_controls.restore_state({})
        super().clear_view()

    def change_db(self, database: Any) -> None:
        """Clear map-local history before rebinding the original geography workflow."""
        if database is not self._map_database:
            self.clear_view()
            self._map_database = database
        super().change_db(database)

    def _append_to_places_list(
        self,
        *args: Any,
        place_handle: PlaceHandle | None = None,
        **kwargs: Any,
    ) -> None:
        """Bind native mutable marker and hover labels to the resolved Place handle."""
        hover_count = len(self.places_found)
        super()._append_to_places_list(*args, **kwargs)
        if place_handle is not None:
            self._map_name_rows.append((self.place_list[-1], 0, place_handle))
            if len(self.places_found) > hover_count:
                self._map_name_rows.append((self.places_found[-1], 0, place_handle))

    def get_title(self):
        """
        Used to set the titlebar in the configuration window.
        """
        return _("GeoPlaces")

    def get_stock(self):
        """
        Returns the name of the stock icon to use for the display.
        This assumes that this icon has already been registered
        as a stock icon.
        """
        return "geo-show-place"

    def get_viewtype_stock(self):
        """Type of view in category"""
        return "geo-show-place"

    def additional_ui(self):
        """
        Specifies the UIManager XML code that defines the menus and buttons
        associated with the interface.
        """
        return _UI_DEF

    def navigation_type(self):
        """
        Indicates the navigation type. Navigation type can be the string
        name of any of the primary objects.
        """
        return "Place"

    def goto_handle(self, handle=None):
        """
        Rebuild the tree with the given places handle as the root.
        """
        if self.osm is None:
            return
        self.places_found = []
        active = self.uistate.get_active("Place")
        if active:
            self._createmap(active)
        else:
            self._createmap(None)

    def show_all_places(self, menu, event, lat, lon):
        """
        Ask to show all places.
        """
        self.show_all = True
        self.nbmarkers = 0
        self._createmap(None)

    def build_tree(self):
        """
        This is called by the parent class when the view becomes visible. Since
        all handling of visibility is now in rebuild_trees, see that for more
        information.
        """
        pass

    def _create_one_place(self, place: Place | None) -> None:
        """
        Create one entry for one place with a lat/lon.
        """
        if (
            place is None
            or self.dbstate.db is not self._map_build_database
            or self.stop
        ):
            return
        if self.nbplaces >= self._config.get("geography.max_places"):
            return
        self._map_scope.append(place.handle)
        descr = _pd.display(self._map_database, place, date=self.place_context_date)
        longitude = place.get_longitude()
        latitude = place.get_latitude()
        latitude, longitude = conv_lat_lon(latitude, longitude, "D.D8")
        self.load_kml_files(place)
        # place.get_longitude and place.get_latitude return
        # one string. We have coordinates when the two values
        # contains non null string.
        if longitude and latitude:
            colour = self.plc_color[int(place.get_type()) + 1]
            if int(place.get_type()) == PlaceType.CUSTOM:
                try:
                    colour = (
                        str(place.get_type()),
                        self.plc_custom_color[str(place.get_type())],
                    )
                except Exception:
                    colour = self.plc_color[PlaceType.CUSTOM + 1]
            self._append_to_places_list(
                descr,
                None,
                "",
                latitude,
                longitude,
                None,
                None,
                EventType.UNKNOWN,
                None,  # person.gramps_id
                place.gramps_id,
                None,  # event.gramps_id
                None,  # family.gramps_id
                color=colour,
                place_handle=place.handle,
            )
        else:
            previous_count = len(self.place_without_coordinates)
            self._append_to_places_without_coord(place.gramps_id, descr)
            if len(self.place_without_coordinates) > previous_count:
                self._map_name_rows.append(
                    (self.place_without_coordinates[-1], 1, place.handle)
                )

    def _createmap(self, place_x: PlaceHandle | None) -> None:
        """Build native marker scope while excluding date Apply during progress callbacks."""
        if self._map_building or not self.dbstate.is_open():
            return
        self._map_building = True
        self._map_database = self.dbstate.db
        self._map_build_database = self._map_database
        self._map_scope = []
        self._map_name_rows = []
        try:
            self._build_place_map(place_x)
        finally:
            self._restore_place_scope = None
            self._map_building = False

    def _build_place_map(self, place_x: PlaceHandle | None) -> None:
        """
        Create all markers for each people's event in the database which has
        a lat/lon.
        """
        if self.osm is None:
            return
        dbstate = self.dbstate
        database = self._map_build_database
        self.place_list = []
        self.places_found = []
        self.place_without_coordinates = []
        self.minlat = 0.0
        self.maxlat = 0.0
        self.minlon = 0.0
        self.maxlon = 0.0
        self.minyear = 9999
        self.maxyear = 0
        self.without = 0
        latitude = ""
        longitude = ""
        self.nbmarkers = 0
        self.nbplaces = 0
        self.remove_all_markers()
        self.message_layer.clear_messages()
        self.message_layer.clear_font_attributes()
        self.kml_layer.clear()
        self.no_show_places_in_status_bar = False
        _col = self._config.get
        self.plc_color = [
            (PlaceType.UNKNOWN, _col("geography.color.unknown")),
            (PlaceType.CUSTOM, _col("geography.color.custom")),
            (PlaceType.COUNTRY, _col("geography.color.country")),
            (PlaceType.STATE, _col("geography.color.state")),
            (PlaceType.COUNTY, _col("geography.color.county")),
            (PlaceType.CITY, _col("geography.color.city")),
            (PlaceType.PARISH, _col("geography.color.parish")),
            (PlaceType.LOCALITY, _col("geography.color.locality")),
            (PlaceType.STREET, _col("geography.color.street")),
            (PlaceType.PROVINCE, _col("geography.color.province")),
            (PlaceType.REGION, _col("geography.color.region")),
            (PlaceType.DEPARTMENT, _col("geography.color.department")),
            (PlaceType.NEIGHBORHOOD, _col("geography.color.neighborhood")),
            (PlaceType.DISTRICT, _col("geography.color.district")),
            (PlaceType.BOROUGH, _col("geography.color.borough")),
            (PlaceType.MUNICIPALITY, _col("geography.color.municipality")),
            (PlaceType.TOWN, _col("geography.color.town")),
            (PlaceType.VILLAGE, _col("geography.color.village")),
            (PlaceType.HAMLET, _col("geography.color.hamlet")),
            (PlaceType.FARM, _col("geography.color.farm")),
            (PlaceType.BUILDING, _col("geography.color.building")),
            (PlaceType.NUMBER, _col("geography.color.number")),
        ]
        # base "villes de france" : 38101 places :
        # createmap : 8'50"; create_markers : 1'23"
        # base "villes de france" : 38101 places :
        # createmap : 8'50"; create_markers : 0'07" with pixbuf optimization
        # base "villes de france" : 38101 places :
        # gramps 3.4 python 2.7 (draw_markers is estimated when moving the map)
        # 38101 places: createmap: 04'32";
        #               create_markers: 0'04"; draw markers: N/A :: 0'03"
        # 65598 places: createmap: 10'03";
        #               create_markers: 0'07"; draw markers: N/A :: 0'05"
        # gramps 3.5 python 2.7 new marker layer
        # 38101 places: createmap: 03'09";
        #               create_markers: 0'01"; draw markers: 0'04"
        # 65598 places: createmap: 08'48";
        #               create_markers: 0'01"; draw markers: 0'07"
        _LOG.debug(
            "%s",
            time.strftime("start createmap : " "%a %d %b %Y %H:%M:%S", time.gmtime()),
        )
        self.custom_places()
        if self._restore_place_scope is not None:
            for handle in self._restore_place_scope:
                if self.stop or self.dbstate.db is not database:
                    break
                self._create_one_place(database.get_place_from_handle(handle))
            self.message_layer.add_message(
                _(
                    "Showing this task's saved places. Use the existing map actions to choose a different scope."
                )
            )
        elif self.show_all:
            self.show_all = False
            try:
                places_handle = database.get_place_handles()
            except Exception:
                return
            progress = ProgressMeter(
                self.window_name, can_cancel=False, parent=self.uistate.window
            )
            length = len(places_handle)
            progress.set_pass(_("Selecting all places"), length)
            for place_hdl in places_handle:
                if self.stop or self.dbstate.db is not database:
                    break
                place = database.get_place_from_handle(place_hdl)
                self._create_one_place(place)
                progress.step()
            progress.close()
        elif self.generic_filter:
            user = self.uistate.viewmanager.user
            place_list = self.generic_filter.apply(database, user=user)
            progress = ProgressMeter(
                self.window_name, can_cancel=False, parent=self.uistate.window
            )
            length = len(place_list)
            progress.set_pass(_("Selecting all places"), length)
            for place_handle in place_list:
                if self.stop or self.dbstate.db is not database:
                    break
                place = database.get_place_from_handle(place_handle)
                self._create_one_place(place)
                progress.step()
            progress.close()
            # reset completely the filter. It will be recreated next time.
            self.generic_filter = None
        elif place_x is not None:
            place = database.get_place_from_handle(place_x)
            self._create_one_place(place)
            if place is None:
                self.message_layer.add_message(
                    _("The selected place is no longer available.")
                )
                return
            self.message_layer.add_message(
                _(
                    "Right click on the map and select 'show all places'"
                    " to show all known places with coordinates. "
                    "You can change the markers color depending on place type. "
                    "You can use filtering."
                )
            )
            if place.get_latitude() != "" and place.get_longitude() != "":
                latitude, longitude = conv_lat_lon(
                    place.get_latitude(), place.get_longitude(), "D.D8"
                )
                if latitude and longitude:
                    zwc = int(config.get("geography.zoom_when_center"))
                    self.osm.set_center_and_zoom(float(latitude), float(longitude), zwc)
        else:
            self.message_layer.add_message(
                _(
                    "Right click on the map and select 'show all places'"
                    " to show all known places with coordinates. "
                    "You can use the history to navigate on the map. "
                    "You can change the markers color depending on place type. "
                    "You can use filtering."
                )
            )
        if self.stop or self.dbstate.db is not database:
            return
        _LOG.debug(" stop createmap.")
        _LOG.debug(
            "%s", time.strftime("begin sort : " "%a %d %b %Y %H:%M:%S", time.gmtime())
        )
        self.sort = sorted(self.place_list, key=operator.itemgetter(0))
        _LOG.debug(
            "%s", time.strftime("  end sort : " "%a %d %b %Y %H:%M:%S", time.gmtime())
        )
        if self.nbmarkers > 500:  # performance issue. Is it the good value ?
            self.message_layer.add_message(
                _("The place name in the status bar is disabled.")
            )
            self.no_show_places_in_status_bar = True
        if self.nbplaces >= self._config.get("geography.max_places"):
            self.message_layer.set_font_attributes(None, None, "red")
            self.message_layer.add_message(
                _("The maximum number of places is reached (%d).")
                % self._config.get("geography.max_places")
            )
            self.message_layer.add_message(_("Some information are missing."))
            self.message_layer.add_message(
                _("Please, use filtering to reduce this number.")
            )
            self.message_layer.add_message(
                _("You can modify this value in the geography option.")
            )
            self.message_layer.add_message(
                _("In this case, it may take time to show all markers.")
            )

        self._create_markers()

    def bubble_message(self, event, lat, lon, marks):
        self.menu = Gtk.Menu()
        menu = self.menu
        message = ""
        prevmark = None
        for mark in marks:
            if message != "":
                add_item = Gtk.MenuItem(label=message)
                add_item.show()
                menu.append(add_item)
                self.itemoption = Gtk.Menu()
                itemoption = self.itemoption
                itemoption.show()
                add_item.set_submenu(itemoption)
                modify = Gtk.MenuItem(label=_("Edit Place"))
                modify.show()
                modify.connect("activate", self.edit_place, event, lat, lon, prevmark)
                itemoption.append(modify)
                center = Gtk.MenuItem(label=_("Center on this place"))
                center.show()
                center.connect("activate", self.center_here, event, lat, lon, prevmark)
                itemoption.append(center)
                place = self.dbstate.db.get_place_from_gramps_id(mark[9])
                hdle = place.get_handle()
                bookm = Gtk.MenuItem(label=_("Bookmark this place"))
                bookm.show()
                bookm.connect("activate", self.add_bookmark_from_popup, hdle)
                itemoption.append(bookm)
            message = "%s" % mark[0]
            prevmark = mark
        add_item = Gtk.MenuItem(label=message)
        add_item.show()
        menu.append(add_item)
        self.itemoption = Gtk.Menu()
        itemoption = self.itemoption
        itemoption.show()
        add_item.set_submenu(itemoption)
        modify = Gtk.MenuItem(label=_("Edit Place"))
        modify.show()
        modify.connect("activate", self.edit_place, event, lat, lon, prevmark)
        itemoption.append(modify)
        center = Gtk.MenuItem(label=_("Center on this place"))
        center.show()
        center.connect("activate", self.center_here, event, lat, lon, prevmark)
        itemoption.append(center)
        place = self.dbstate.db.get_place_from_gramps_id(mark[9])
        hdle = place.get_handle()
        bookm = Gtk.MenuItem(label=_("Bookmark this place"))
        bookm.show()
        bookm.connect("activate", self.add_bookmark_from_popup, hdle)
        itemoption.append(bookm)
        menu.popup_at_pointer(event)
        return 1

    def add_specific_menu(self, menu, event, lat, lon):
        """
        Add specific entry to the navigation menu.
        """
        menu.append(Gtk.SeparatorMenuItem())

        add_item = Gtk.MenuItem(label=_("Show all places"))
        add_item.connect("activate", self.show_all_places, event, lat, lon)
        menu.append(add_item)
        add_item = Gtk.MenuItem(label=_("Centering on Place"))
        menu.append(add_item)
        self.itemoption = Gtk.Menu()
        itemoption = self.itemoption
        add_item.set_submenu(itemoption)
        oldplace = ""
        for mark in self.sort:
            if mark[0] != oldplace:
                oldplace = mark[0]
                modify = Gtk.MenuItem(label=mark[0])
                modify.connect(
                    "activate", self.goto_place, float(mark[3]), float(mark[4])
                )
                itemoption.append(modify)

    def goto_place(self, obj, lat, lon):
        """
        Center the map on latitude, longitude.
        """
        self.set_center(None, None, lat, lon)

    def get_default_gramplets(self):
        """
        Define the default gramplets for the sidebar and bottombar.
        """
        return (("Place Filter",), ())

    def specific_options(self, configdialog):
        """
        Add specific entry to the preference menu.
        Must be done in the associated view.
        """
        grid = Gtk.Grid()
        grid.set_border_width(12)
        grid.set_column_spacing(6)
        grid.set_row_spacing(6)
        configdialog.add_color(grid, _("Unknown"), 1, "geography.color.unknown", col=1)
        configdialog.add_color(grid, _("Custom"), 2, "geography.color.custom", col=1)
        configdialog.add_color(
            grid, _("Locality"), 3, "geography.color.locality", col=1
        )
        configdialog.add_color(grid, _("Street"), 4, "geography.color.street", col=1)
        configdialog.add_color(
            grid, _("Neighborhood"), 5, "geography.color.neighborhood", col=1
        )
        configdialog.add_color(grid, _("Borough"), 6, "geography.color.borough", col=1)
        configdialog.add_color(grid, _("Village"), 7, "geography.color.village", col=1)
        configdialog.add_color(grid, _("Hamlet"), 8, "geography.color.hamlet", col=1)
        configdialog.add_color(grid, _("Farm"), 9, "geography.color.farm", col=1)
        configdialog.add_color(
            grid, _("Building"), 10, "geography.color.building", col=1
        )
        configdialog.add_color(grid, _("Number"), 11, "geography.color.number", col=1)
        configdialog.add_color(grid, _("Country"), 1, "geography.color.country", col=4)
        configdialog.add_color(grid, _("State"), 2, "geography.color.state", col=4)
        configdialog.add_color(grid, _("County"), 3, "geography.color.county", col=4)
        configdialog.add_color(
            grid, _("Province"), 4, "geography.color.province", col=4
        )
        configdialog.add_color(grid, _("Region"), 5, "geography.color.region", col=4)
        configdialog.add_color(
            grid, _("Department"), 6, "geography.color.department", col=4
        )
        configdialog.add_color(
            grid, _("District"), 7, "geography.color.district", col=4
        )
        configdialog.add_color(grid, _("Parish"), 8, "geography.color.parish", col=4)
        configdialog.add_color(grid, _("City"), 9, "geography.color.city", col=4)
        configdialog.add_color(grid, _("Town"), 10, "geography.color.town", col=4)
        configdialog.add_color(
            grid, _("Municipality"), 11, "geography.color.municipality", col=4
        )
        self.custom_places()
        if len(self.plc_custom_color) > 0:
            configdialog.add_text(grid, _("Custom places name"), 12)
            start = 13
            for color in self.plc_custom_color.keys():
                cust_col = "geography.color." + color.lower()
                row = start if start % 2 else start - 1
                column = 1 if start % 2 else 4
                configdialog.add_color(grid, color, row, cust_col, col=column)
                start += 1
        return _("The places marker color"), grid

    def custom_places(self):
        """
        looking for custom places
        if not registered, register it.
        """
        self.plc_custom_color = defaultdict(set)
        for place in self.dbstate.db.iter_places():
            if int(place.get_type()) == PlaceType.CUSTOM:
                cust_col = "geography.color." + str(place.get_type()).lower()
                try:
                    color = self._config.get(cust_col)
                except Exception:
                    color = "#008b00"
                    self._config.register(cust_col, color)
                if str(place.get_type()) not in self.plc_custom_color.keys():
                    self.plc_custom_color[str(place.get_type())] = color.lower()
