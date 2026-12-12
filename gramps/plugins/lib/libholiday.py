# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2008-2009  Brian G. Matherly
# Copyright (C) 2009       Rob G. Healey <robhealey1@gmail.com>
# Copyright (C) 2014       Vlada Perić <vlada.peric@gmail.com>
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

# ------------------------------------------------------------------------
#
# python modules
#
# ------------------------------------------------------------------------
from __future__ import annotations
from xml.parsers import expat
import ast
import datetime
import logging
import math
import operator
import os
from calendar import monthrange
from collections.abc import Iterator

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.const import USER_PLUGINS, DATA_DIR
from gramps.gen.lib.gcalendar import gregorian_ymd, hebrew_sdn

LOG = logging.getLogger(__name__)


# ------------------------------------------------------------------------
#
# Support functions
#
# ------------------------------------------------------------------------
def g2iso(dow):
    """Converst Gramps day of week to ISO day of week"""
    # Gramps: SUN = 1
    # ISO: MON = 1
    return (dow + 5) % 7 + 1


def easter(year):
    """
    Computes the year/month/day of easter. Based on work by
    J.-M. Oudin (1940) and is reprinted in the "Explanatory Supplement
    to the Astronomical Almanac", ed. P. K.  Seidelmann (1992).  Note:
    Ash Wednesday is 46 days before Easter Sunday.
    """
    c = year // 100
    n = year - 19 * (year // 19)
    k = (c - 17) // 25
    i = c - c // 4 - (c - k) // 3 + 19 * n + 15
    i = i - 30 * (i // 30)
    i = i - (i // 28) * (1 - (i // 28) * (29 // (i + 1)) * ((21 - n) // 11))
    j = year + year // 4 + i + 2 - c + c // 4
    j = j - 7 * (j // 7)
    l = i - j
    month = 3 + (l + 40) // 44
    day = l + 28 - 31 * (month // 4)
    return "%d/%d/%d" % (year, month, day)


def julian_easter(year):
    """
    Computes the year/month/day of Eastern Orthodox Easter, given in the
    Gregorian calendar. Implements the Jean Meeus algorithm. Valid: 1900-2099.
    """
    a = year % 4
    b = year % 7
    c = year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month = int(math.floor((d + e + 114) / 31))
    day = ((d + e + 114) % 31) + 1

    # produced date was in the Julian calendar, add 13 days to it
    day = day + 13

    if month == 3 and day > 31:
        day = day - 31
        month = 4
    elif month == 4 and day > 30:
        day = day - 30
        month = 5

    return "%d/%d/%d" % (year, month, day)


def passover(year):
    """
    Returns the date of Passover in a given Gregorian year.
    """
    heb_year = year + 3760
    heb = hebrew_sdn(heb_year, 8, 15)  # Passover, 15 Nissan

    return "%d/%d/%d" % gregorian_ymd(heb)


def hanuka(year):
    """
    Returns the date of first day of Hanuka in a given Gregorian year.
    We can't use passover as an offset, because the year length changes.
    The hebrew year have 6 possible lengths.
    """
    heb_year = (
        year + 3761
    )  # Not 3760, because Hanuka is in Nov/Dec of the previous year
    heb = hebrew_sdn(heb_year, 3, 25)  # Hanuka, 25 Kislev

    return "%d/%d/%d" % gregorian_ymd(heb)


def dst(year, area="us"):
    """
    Return Daylight Saving Time start/stop in a given area ("us", "eu").
    US calculation valid 1976-2099; EU 1996-2099
    """
    if area == "us":
        if year > 2006:
            start = "%d/%d/%d" % (
                year,
                3,
                14 - (math.floor(1 + year * 5 / 4) % 7),
            )  # March
            stop = "%d/%d/%d" % (
                year,
                11,
                7 - (math.floor(1 + year * 5 / 4) % 7),
            )  # November
        else:
            start = "%d/%d/%d" % (
                year,
                4,
                (2 + 6 * year - math.floor(year / 4)) % 7 + 1,
            )  # April
            stop = "%d/%d/%d" % (
                year,
                10,
                (31 - (math.floor(year * 5 / 4) + 1) % 7),
            )  # October
    elif area == "eu":
        start = "%d/%d/%d" % (
            year,
            3,
            (31 - (math.floor(year * 5 / 4) + 4) % 7),
        )  # March
        stop = "%d/%d/%d" % (year, 10, (31 - (math.floor(year * 5 / 4) + 1) % 7))  # Oct
    return (start, stop)


def dow(y, m, d):
    """Return the ISO day of week for the given year, month and day."""
    return datetime.date(y, m, d).isoweekday()


def cmp(a, b):
    """
    Replacement for older Python's cmp.
    """
    return (a > b) - (a < b)


def _calendar_value(value: str, year: int) -> str:
    """Resolve supported moving feasts and daylight-saving selectors for one year."""
    if not value.startswith(">") and "/" in value:
        return value
    key = "".join(value.removeprefix(">").split()).replace('"', "'")
    functions = {
        "easter(y)": easter,
        "julian_easter(y)": julian_easter,
        "passover(y)": passover,
        "hanuka(y)": hanuka,
    }
    if key in functions:
        return functions[key](year)
    for area in ("us", "eu"):
        for index in (0, 1):
            if key == f"dst(y,'{area}')[{index}]" or (
                area == "us" and key == f"dst(y)[{index}]"
            ):
                return dst(year, area)[index]
    raise ValueError("Unsupported calendar date selector")


def _calendar_condition(text: str, base: datetime.date, date: datetime.date) -> bool:
    """Interpret the calendar's integer, weekday and year predicates as data."""
    if not text:
        return True
    if len(text) > 512:
        raise ValueError("Calendar condition too long")
    values = {"y": base.year, "m": base.month, "d": base.day}
    comparisons = {
        ast.Eq: operator.eq,
        ast.NotEq: operator.ne,
        ast.Gt: operator.gt,
        ast.GtE: operator.ge,
        ast.Lt: operator.lt,
        ast.LtE: operator.le,
    }

    def resolve(node: ast.expr) -> int:
        """Accept only calendar primitives, not general Python objects or calls."""
        match node:
            case ast.Constant(value=int(number)):
                return number
            case ast.Name(id=name) if name in values:
                return values[name]
            case ast.Call(ast.Attribute(ast.Name("date"), "weekday"), [], []):
                return date.weekday()
            case ast.Call(ast.Name("dow"), [year, month, day], []):
                return dow(resolve(year), resolve(month), resolve(day))
            case ast.Call(ast.Name("cmp"), [left, right], []):
                return cmp(resolve(left), resolve(right))
            case ast.BinOp(left, ast.Sub(), right):
                return resolve(left) - resolve(right)
            case ast.BinOp(left, ast.Add(), right):
                return resolve(left) + resolve(right)
            case ast.BinOp(left, ast.Mod(), right):
                return resolve(left) % resolve(right)
            case ast.UnaryOp(ast.Not(), operand):
                return not resolve(operand)
            case ast.UnaryOp(ast.USub(), operand):
                return -resolve(operand)
            case ast.BoolOp(ast.And(), terms):
                return all(resolve(term) for term in terms)
            case ast.BoolOp(ast.Or(), terms):
                return any(resolve(term) for term in terms)
            case ast.Compare(left, [op], [right]) if type(op) in comparisons:
                return comparisons[type(op)](resolve(left), resolve(right))
        raise ValueError("Unsupported calendar predicate")

    return bool(resolve(ast.parse(text.strip(), mode="eval").body))


# ------------------------------------------------------------------------
#
# HolidayTable
#
# ------------------------------------------------------------------------
class HolidayTable:
    """
    HolidayTable is a class which provides holidays for various
    countries and years.
    """

    __holiday_files: list[str] = []
    __countries: list[str] = []

    def __init__(self):
        """
        Find the holiday files and load the countries if it has not already
        been done.
        """
        if not HolidayTable.__holiday_files:
            self.__find_holiday_files()

        if not HolidayTable.__countries:
            self.__build_country_list()

        # Initialize the holiday table to be empty
        self.__holidays = {}
        self.__init_table()

    def __find_holiday_files(self):
        """
        Looks in multiple places for holidays.xml files
        It will search for the file in user's plugin directories first,
        then it will search in program's plugins directories.
        """

        holiday_file = "holidays.xml"

        # Look for holiday files in the user plugins directory and all
        # subdirectories.
        for dirpath, dirnames, filenames in os.walk(USER_PLUGINS):
            holiday_full_path = os.path.join(dirpath, holiday_file)
            if os.path.exists(holiday_full_path):
                HolidayTable.__holiday_files.append(holiday_full_path)

        # Look for holiday files in the installation data directory and all
        # subdirectories.
        for dirpath, dirnames, filenames in os.walk(DATA_DIR):
            holiday_full_path = os.path.join(dirpath, holiday_file)
            if os.path.exists(holiday_full_path):
                HolidayTable.__holiday_files.append(holiday_full_path)

    def __build_country_list(self):
        """Generate the list of countries that have holiday information."""
        for holiday_file_path in HolidayTable.__holiday_files:
            parser = _Xml2Obj()
            root_element = parser.parse(holiday_file_path)
            for country_element in root_element.get_children():
                if country_element.get_name() == "country":
                    country_name = country_element.get_attribute("name")
                    if country_name not in HolidayTable.__countries:
                        HolidayTable.__countries.append(_(country_name))

    def __init_table(self):
        """Initialize the holiday table structure."""
        for month in range(1, 13):
            self.__holidays[month] = {}
            for day in range(1, 32):
                self.__holidays[month][day] = []

    def get_countries(self):
        """
        Get all the country names that holidays are available for.

        @return: nothing
        """
        return HolidayTable.__countries

    def load_holidays(self, year: int, country: str) -> None:
        """
        Load the holiday table for the specified year and country.
        This must be called before get_holidays().

        @param year: The year for which the holidays should be loaded.
            Example: 2010
        @type year: int
        @param country: The country for which the holidays should be loaded.
            Example: "United States"
        @type country: str
        @return: nothing
        """
        self.__init_table()
        for holiday_file_path in HolidayTable.__holiday_files:
            parser = _Xml2Obj()
            element = parser.parse(holiday_file_path)
            calendar = _Holidays(element, country)
            for date, text in calendar.occurrences(year):
                self.__holidays[date.month][date.day].append(_(text))

    def get_holidays(self, month, day):
        """
        Get the holidays for the given day of the year.

        @param month: The month for the requested holidays.
            Example: 1
        @type month: int
        @param month: The day for the requested holidays.
            Example: 1
        @type month: int
        @return: An array of strings with holiday names.
        @return type: [str]
        """
        return self.__holidays[month][day]


# ------------------------------------------------------------------------
#
# _Element
#
# ------------------------------------------------------------------------
class _Element:
    """A parsed XML element"""

    def __init__(self, name, attributes):
        "Element constructor"
        # The element's tag name
        self.__name = name
        # The element's attribute dictionary
        self.__attributes = attributes
        # The element's child element list (sequence)
        self.__children = []

    def add_child(self, element):
        "Add a reference to a child element"
        self.__children.append(element)

    def get_attribute(self, key):
        "Get an attribute value"
        return self.__attributes.get(key)

    def get_attributes(self):
        "Get all the attributes"
        return self.__attributes

    def get_name(self):
        """Get the name of this element."""
        return self.__name

    def get_children(self):
        """Get the children elements for this element."""
        return self.__children


# ------------------------------------------------------------------------
#
# _Xml2Obj
#
# ------------------------------------------------------------------------
class _Xml2Obj:
    """XML to Object"""

    def __init__(self):
        self.root = None
        self.nodeStack = []

    def start_element(self, name, attributes):
        "SAX start element even handler"
        # Instantiate an Element object
        element = _Element(name, attributes)
        # Push element onto the stack and make it a child of parent
        if len(self.nodeStack) > 0:
            parent = self.nodeStack[-1]
            parent.add_child(element)
        else:
            self.root = element
        self.nodeStack.append(element)

    def end_element(self, name):
        "SAX end element event handler"
        self.nodeStack = self.nodeStack[:-1]

    def parse(self, filename):
        "Create a SAX parser and parse filename"
        parser = expat.ParserCreate()
        # SAX event handlers
        parser.StartElementHandler = self.start_element
        parser.EndElementHandler = self.end_element
        # Parse the XML File
        with open(filename, "rb") as xml_file:
            parser.ParseFile(xml_file)
        return self.root


# ------------------------------------------------------------------------
#
# _Holidays
#
# ------------------------------------------------------------------------
class _Holidays:
    """Class used to read XML holidays to add to calendar."""

    MONTHS = [
        "jan",
        "feb",
        "mar",
        "apr",
        "may",
        "jun",
        "jul",
        "aug",
        "sep",
        "oct",
        "nov",
        "dec",
    ]
    DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    WORKDAY = list(range(5))  # indexes into above
    WEEKEND = (5, 6)  # indexes into above

    def __init__(self, elements: _Element, country: str = "US") -> None:
        """Keep the original selectors for repeated years and country changes."""
        self.debug = 0
        self.elements = elements
        self.country = country
        self.dates: list[dict[str, str]] = []
        self.initialize()

    def set_country(self, country):
        """Set the contry of holidays to read"""
        self.country = country
        self.dates = []
        self.initialize()

    def initialize(self):
        """Parse the holiday date XML items"""
        for country_set in self.elements.get_children():
            if (
                country_set.get_name() == "country"
                and _(country_set.get_attribute("name")) == self.country
            ):
                for date in country_set.get_children():
                    if date.get_name() == "date":
                        data = {
                            "value": "",
                            "name": "",
                            "offset": "",
                            "type": "",
                            "if": "",
                        }  # defaults
                        for attr in date.get_attributes():
                            data[attr] = date.get_attribute(attr)
                        self.dates.append(data)

    def get_daynames(self, year: int, month: int, dayname: str) -> list[int]:
        """Get the items for a particular year/month and day of week"""
        if self.debug:
            print("%s's in %d %d..." % (dayname, month, year))

        retval = [0]
        day_of_week = self.DAYS.index(dayname)
        for day in range(1, 32):
            try:
                date = datetime.date(year, month, day)
            except ValueError:
                continue
            if date.weekday() == day_of_week:
                retval.append(day)

        if self.debug:
            print("day_of_week=", day_of_week, "days=", retval)

        return retval

    def _dates(self, value: str, year: int) -> Iterator[datetime.date]:
        """Expand explicit, wildcard and ordinal weekday selectors in date order."""
        parts = _calendar_value(value, year).split("/")
        if len(parts) not in (3, 4):
            raise ValueError("Invalid calendar selector")
        base_year = year if parts[0] == "*" else int(parts[0])
        selector = parts[1] if len(parts) == 3 else parts[3]
        if selector == "*":
            months = range(1, 13)
        else:
            month = (
                self.MONTHS.index(selector) + 1
                if selector in self.MONTHS
                else int(selector)
            )
            months = range(month, month + 1)
        for month in months:
            if len(parts) == 4:
                weekdays = self.get_daynames(base_year, month, parts[2])
                index = int(parts[1])
                if 0 < abs(index) < len(weekdays):
                    yield datetime.date(base_year, month, weekdays[index])
            elif parts[2] == "*":
                for day in range(1, monthrange(base_year, month)[1] + 1):
                    yield datetime.date(base_year, month, day)
            else:
                day = int(parts[2])
                if day > monthrange(base_year, month)[1] and (
                    selector == "*" or (month == 2 and day == 29)
                ):
                    continue
                yield datetime.date(base_year, month, day)

    def _offset(self, base: datetime.date, offset: str) -> datetime.date:
        """Apply a signed day offset or find the nearest matching weekday."""
        if not offset:
            return base
        if offset.lstrip("+-").isdigit():
            return base + datetime.timedelta(days=int(offset))
        direction = -1 if offset.startswith("-") else 1
        name = offset.lstrip("+-")
        if name == "workday":
            eligible = self.WORKDAY
        elif name == "weekend":
            eligible = list(self.WEEKEND)
        else:
            eligible = [self.DAYS.index(name)]
        distance = min((direction * (day - base.weekday())) % 7 for day in eligible)
        return base + datetime.timedelta(days=direction * distance)

    def occurrences(self, year: int) -> Iterator[tuple[datetime.date, str]]:
        """Calculate each rule once in document order, isolating invalid entries."""
        for rule in self.dates:
            try:
                for base in self._dates(rule["value"], year):
                    date = self._offset(base, rule["offset"])
                    if date.year == year and _calendar_condition(
                        rule["if"], base, date
                    ):
                        yield date, rule["name"]
            except (ValueError, SyntaxError, ArithmeticError, RecursionError):
                LOG.warning("Ignoring an invalid holiday calendar rule")

    def check_date(self, date: datetime.date) -> list[str]:
        """Return names for one date without retaining a previous year's results."""
        return [name for match, name in self.occurrences(date.year) if match == date]
