#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 Gerald Britton <gerald.britton@gmail.com>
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

# ------------------------------------------------------------------------
#
# Glade
#
# ------------------------------------------------------------------------

"""
Glade file operations

This module exports the Glade class.

"""

# ------------------------------------------------------------------------
#
# Python modules
#
# ------------------------------------------------------------------------
from collections import deque
from collections.abc import Sequence
import sys
import os
from gi.repository import Gtk

# ------------------------------------------------------------------------
#
# gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GLADE_DIR, GRAMPS_LOCALE as glocale
from gramps.gen.constfunc import is_quartz

_ = glocale.translation.gettext

# ------------------------------------------------------------------------
#
# Glade class. Derived from Gtk.Builder
#
# ------------------------------------------------------------------------


class Glade(Gtk.Builder):
    """
    Glade class: Manage glade files as Gtk.Builder objects
    """

    _ALLOWED_ATTRIBUTES = {
        "__toplevel",
        "__filename",
        "__dirname",
        "_Glade__toplevel",
        "_Glade__filename",
        "_Glade__dirname",
    }

    def __setattr__(self, name: str, value: object) -> None:
        """Keep the builder's allowed attribute set closed."""
        if not hasattr(self, name) and name not in self._ALLOWED_ATTRIBUTES:
            raise AttributeError(f"Ad-hoc attribute {name} is not permitted.")
        super().__setattr__(name, value)

    def __init__(
        self,
        filename: str | None = None,
        dirname: str | None = None,
        toplevel: str | None = None,
        also_load: Sequence[str] = (),
    ) -> None:
        """
        Class Constructor: Returns a new instance of the Glade class

        :type  filename: string or None
        :param filename: The name of the glade file to be used. Defaults to None
        :type  dirname: string or None
        :param dirname: The directory to search for the glade file. Defaults to
                    None which will cause a search for the file in the default
                    directory followed by the directory of the calling module.
        :type  toplevel: string or None
        :param toplevel: The toplevel object to search for in the glade file.
                     Defaults to None, which will cause a search for a toplevel
                     matching the supplied name.
        :type  also_load: list of strings
        :param also_load: Additional toplevel objects to load from the glade
                     file.  These are typically liststore or other objects
                     needed to operate the toplevel object.
                     Defaults to [] (empty list), which will not load
                     additional objects.
        :rtype:   object reference
        :returns:  reference to the newly-created Glade instance

        This operates in two modes; when no toplevel parameter is supplied,
        the entire Glade file is loaded. It is the responsibility of the user
        to make sure ALL toplevel objects are destroyed.

        When a toplevel parameter is supplied, only that object and any
        additional objects requested in the also_load parameter are loaded.
        The user only has to destroy the requested toplevel objects.
        """
        Gtk.Builder.__init__(self)
        self.set_translation_domain(glocale.get_localedomain())

        if filename is None:
            module = os.path.basename(sys._getframe(1).f_code.co_filename)
            filename = (module.rpartition(".")[0] + ".glade").lstrip("_").lower()
        if dirname is None:
            path = os.path.join(GLADE_DIR, filename)
            if not os.path.exists(path):
                dirname = os.path.dirname(sys._getframe(1).f_code.co_filename)
                path = os.path.join(dirname, filename)
        else:
            path = os.path.join(dirname, filename)

        self.__dirname, self.__filename = os.path.split(path)
        with open(path, "r", encoding="utf-8") as builder_file:
            data = builder_file.read()
        if is_quartz():
            data = data.replace("GDK_CONTROL_MASK", "GDK_META_MASK")
        if toplevel:
            self.add_objects_from_string(data, [toplevel, *also_load])
            self.__toplevel = self.get_object(toplevel)
        else:
            self.add_from_string(data)
            # first, use filename as possible toplevel widget name
            self.__toplevel = self.get_object(filename.rpartition(".")[0])

            # next try lowercase filename as possible widget name
            if not self.__toplevel:
                self.__toplevel = self.get_object(filename.rpartition(".")[0].lower())

                if not self.__toplevel:
                    # if no match found, search for first toplevel widget
                    for obj in self.get_objects():
                        if hasattr(obj, "get_toplevel"):
                            self.__toplevel = obj.get_toplevel()
                            break
                    else:
                        self.__toplevel = None

    @property
    def filename(self) -> str:
        """
        filename: return filename of glade file
        :rtype:   string
        :returns:  filename of glade file
        """
        return self.__filename

    @property
    def dirname(self) -> str:
        """
        dirname: return directory where glade file found
        :rtype:   string
        :returns:  directory where glade file found
        """
        return self.__dirname

    @property
    def toplevel(self) -> Gtk.Widget | None:
        """
        toplevel: return toplevel object
        :rtype:   object
        :returns:  toplevel object
        """
        return self.__toplevel

    @toplevel.setter
    def toplevel(self, toplevel: str) -> None:
        """Select a named object from the existing builder."""
        self.__toplevel = self.get_object(toplevel)

    def name_control_row(self, prefix: str, fields: dict[str, str]) -> None:
        """Give each control in a repeated row its translated row and field name."""
        row = self.get_object(f"{prefix}_lbl").get_text().strip()
        for suffix, column in fields.items():
            control = self.get_object(f"{prefix}_{suffix}")
            control.get_accessible().set_name(
                _("%(row)s: %(column)s") % {"row": row, "column": column}
            )

    def get_child_object(
        self, value: str, toplevel: str | Gtk.Widget | None = None
    ) -> Gtk.Widget | None:
        """
        get_child_object: search for a child object, by name, within a given
                          toplevel.  If no toplevel argument is supplied, use
                          the toplevel attribute for this instance
        :type  value: string
        :param value: The name of the child object to find
        :type  toplevel: string
        :param toplevel: The name of the toplevel object to us
        :rtype:   object
        :returns:  child object
        """
        if not toplevel:
            toplevel = self.__toplevel
            if not toplevel:
                raise ValueError("Top level object required")

        if isinstance(toplevel, str):
            toplevel = self.get_object(toplevel)
            if toplevel is None:
                return None

        # Simple Breadth-First Search

        queue = deque([toplevel])
        while queue:
            obj = queue.popleft()
            obj_id = Gtk.Buildable.get_name(obj)
            if obj_id == value:
                return obj
            if hasattr(obj, "get_children"):
                queue.extend(obj.get_children())

        return None


def require_toplevel(builder: Glade) -> Gtk.Widget:
    """Require a root only for callers that need a visible form."""
    root = builder.toplevel
    if root is None:
        raise ValueError(_("No top-level widget was found in %s.") % builder.filename)
    return root
