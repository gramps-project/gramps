#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2005  Donald N. Allingham
# Copyright (C) 2012       Benny Malengier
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
Gender statistics kept in Gramps database.
"""

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .person import Person


# -------------------------------------------------------------------------
#
# GenderStats
#
# -------------------------------------------------------------------------
class GenderStats:
    """
    Class for keeping track of statistics related to Given Name vs. Gender.

    This allows the tracking of the likelihood of a person's given name
    indicating the gender of the person.
    """

    def __init__(self, stats: dict[str, tuple[int, int, int]] | None = None) -> None:
        """Start with persisted counts and no outstanding transaction."""
        self._pending: dict[str, tuple[int, int, int] | None] | None = None
        if stats is None:
            self.stats = {}
        else:
            # Current use of GenderStats is such that a shallow copy suffices.
            self.stats = stats

    def begin_changes(self) -> None:
        """Remember only names touched by the active database transaction."""
        self._pending = {}

    def finish_changes(self, committed: bool) -> None:
        """Restore previous counts after an aborted save."""
        if self._pending is not None and not committed:
            for name, counts in self._pending.items():
                if counts is None:
                    self.stats.pop(name, None)
                else:
                    self.stats[name] = counts
        self._pending = None

    def save_stats(self):
        """
        Return the stats for saving.
        """
        return self.stats

    def clear_stats(self):
        """
        Clear the stats.
        """
        if self._pending is not None:
            for name, counts in self.stats.items():
                self._pending.setdefault(name, counts)
        self.stats = {}
        return self.stats

    def name_stats(self, name):
        """
        Return stats for a name.
        """
        if name in self.stats:
            return self.stats[name]
        return (0, 0, 0)

    def count_name(self, name, gender):
        """
        Count a given name under gender in the gender stats.
        """
        keyname = _get_key_from_name(name)
        if not keyname:
            return

        self._set_stats(keyname, gender)

    def count_person(self, person, undo=0):
        """
        Add a person to the stats.
        """
        if not person:
            return
        # Let the Person do their own counting later

        keyname = _get_key(person)
        if not keyname:
            return

        gender = person.get_gender()
        self._set_stats(keyname, gender, undo)

    def _set_stats(self, keyname, gender, undo=0):
        if self._pending is not None:
            self._pending.setdefault(keyname, self.stats.get(keyname))
        male, female, unknown = self.name_stats(keyname)
        if not undo:
            increment = 1
        else:
            increment = -1

        if gender == Person.MALE:
            male += increment
            male = max(male, 0)
        elif gender == Person.FEMALE:
            female += increment
            female = max(female, 0)
        elif gender in (Person.UNKNOWN, Person.OTHER):
            unknown += increment
            unknown = max(unknown, 0)

        self.stats[keyname] = (male, female, unknown)

    def uncount_person(self, person):
        """
        Remove person from stats.
        """
        return self.count_person(person, undo=1)

    def guess_gender(self, name):
        """
        Attempt to guess gender of person given a name.
        """
        name = _get_key_from_name(name)
        if not name or name not in self.stats:
            return Person.UNKNOWN

        male, female, unknown = self.stats[name]
        if unknown == 0:
            if male and not female:
                return Person.MALE
            if female and not male:
                return Person.FEMALE

        if male > (2 * female):
            return Person.MALE

        if female > (2 * male):
            return Person.FEMALE

        return Person.UNKNOWN


def _get_key(person):
    name = person.get_primary_name().get_first_name()
    return _get_key_from_name(name)


def _get_key_from_name(name):
    return name.split(" ")[0].replace("?", "")
