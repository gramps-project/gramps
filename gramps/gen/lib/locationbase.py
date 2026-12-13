#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2010       Nick Hall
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
LocationBase class for Gramps.
"""


# -------------------------------------------------------------------------
#
# LocationBase
#
# -------------------------------------------------------------------------
class LocationBase:
    """
    Base class for all things Address.
    """

    street: str
    locality: str
    city: str
    county: str
    state: str
    country: str
    postal: str
    phone: str

    def __init__(self, source: "LocationBase | None" = None) -> None:
        """
        Create a LocationBase object, copying from the source object if it
        exists.
        """
        if source:
            self.street = source.street
            self.locality = source.locality
            self.city = source.city
            self.county = source.county
            self.state = source.state
            self.country = source.country
            self.postal = source.postal
            self.phone = source.phone
        else:
            self.street = ""
            self.locality = ""
            self.city = ""
            self.county = ""
            self.state = ""
            self.country = ""
            self.postal = ""
            self.phone = ""

    def serialize(self):
        """
        Convert the object to a serialized tuple of data.
        """
        return (
            self.street,
            self.locality,
            self.city,
            self.county,
            self.state,
            self.country,
            self.postal,
            self.phone,
        )

    def unserialize(self, data):
        """
        Convert a serialized tuple of data to an object.
        """
        (
            self.street,
            self.locality,
            self.city,
            self.county,
            self.state,
            self.country,
            self.postal,
            self.phone,
        ) = data
        return self

    def get_text_data_list(self):
        """
        Return the list of all textual attributes of the object.

        :returns: Returns the list of all textual attributes of the object.
        :rtype: list
        """
        return [
            self.street,
            self.locality,
            self.city,
            self.county,
            self.state,
            self.country,
            self.postal,
            self.phone,
        ]

    def get_address_lines(self):
        """
        Return a list of non-empty address lines for the Location suitable for
        producing a formatted address.

        :returns: A list of address lines for the Location.
        :rtype: list
        """
        addr_lines = [
            self.street,
            self.locality,
            self.city,
            self.county,
            self.state,
            self.postal,
            self.country,
        ]
        return [line for line in addr_lines if line]

    def set_street(self, val: str) -> None:
        """Set the street portion of the Location."""
        self.street = val

    def get_street(self) -> str:
        """Return the street portion of the Location."""
        return self.street

    def set_locality(self, val: str) -> None:
        """Set the locality portion of the Location."""
        self.locality = val

    def get_locality(self) -> str:
        """Return the locality portion of the Location."""
        return self.locality

    def set_city(self, data: str) -> None:
        """Set the city name of the LocationBase object."""
        self.city = data

    def get_city(self) -> str:
        """Return the city name of the LocationBase object."""
        return self.city

    def set_postal_code(self, data: str) -> None:
        """Set the postal code of the LocationBase object."""
        self.postal = data

    def get_postal_code(self) -> str:
        """Return the postal code of the LocationBase object."""
        return self.postal

    def set_phone(self, data: str) -> None:
        """Set the phone number of the LocationBase object."""
        self.phone = data

    def get_phone(self) -> str:
        """Return the phone number of the LocationBase object."""
        return self.phone

    def set_state(self, data: str) -> None:
        """Set the state name of the LocationBase object."""
        self.state = data

    def get_state(self) -> str:
        """Return the state name of the LocationBase object."""
        return self.state

    def set_country(self, data: str) -> None:
        """Set the country name of the LocationBase object."""
        self.country = data

    def get_country(self) -> str:
        """Return the country name of the LocationBase object."""
        return self.country

    def set_county(self, data: str) -> None:
        """Set the county name of the LocationBase object."""
        self.county = data

    def get_county(self) -> str:
        """Return the county name of the LocationBase object."""
        return self.county
