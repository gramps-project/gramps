#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2009       Brian G. Matherly
# Copyright (C) 2009       Peter G. Landgren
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
Some independent constants/functions that can be safely imported
without any translation happening yet.  Do _not_ add imports that will
perform a translation on import, eg Gtk.
"""

# ------------------------------------------------------------------------
#
# python modules
#
# ------------------------------------------------------------------------
import platform
import sys
import os
from pathlib import Path
from typing import overload

# -------------------------------------------------------------------------
#
# Platforms
# Never test on LINUX, handle Linux in the else statement as default
#
# -------------------------------------------------------------------------
LINUX = ["Linux", "linux", "linux2"]
MACOS = ["Darwin", "darwin"]
WINDOWS = ["Windows", "win32"]

# -------------------------------------------------------------------------
#
# Platform determination functions
#
# -------------------------------------------------------------------------


def lin() -> bool:
    """
    Return True if a linux system
    Note: Normally do as linux in else statement of a check !
    """
    return platform.system() in LINUX


def mac() -> bool:
    """
    Return True if a Macintosh system
    """
    return platform.system() in MACOS


def win() -> bool:
    """
    Return True if a windows system
    """
    return platform.system() in WINDOWS


## The following functions do import gtk, but only when called. They
## should only be called after translation system has been
## initialized!


def is_quartz() -> bool:
    """
    Tests to see if Python is currently running with gtk and
    windowing system is Mac OS-X's "quartz".
    """
    if mac():
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gtk
            from gi.repository import Gdk
        except ImportError:
            return False
        return type(Gdk.Display.get_default()).__name__.endswith("QuartzDisplay")
    return False


def has_display() -> bool:
    """
    Tests to see if Python is currently running with gtk
    """
    arguments, sys.argv = sys.argv, sys.argv[:1]
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gtk
        from gi.repository import Gdk

        result = Gtk.init_check(arguments[:])
        available = result[0] if isinstance(result, tuple) else result
        return bool(available and Gdk.Display.get_default())
    except Exception:
        return False
    finally:
        sys.argv = arguments


# A couple of places add menu accelerators using <alt>, which doesn't
# work with Gtk-quartz. <Meta> is the usually correct replacement, but
# in one case the key is a number, and <meta>number is used by Spaces
# (a mac feature), so we'll use control instead.


def mod_key() -> str:
    """
    Returns a string to pass to an accelerator map.
    """

    if is_quartz():
        return "<ctrl>"

    return "<alt>"


@overload
def get_env_var(name: str | None, default: str) -> str: ...


@overload
def get_env_var(name: str | None, default: None = None) -> str | None: ...


def get_env_var(name: str | None, default: str | None = None) -> str | None:
    """
    Returns the value of the specified environment variable, or default if the variable is not defined.
    """
    return os.environ.get(name, default) if name else default


def get_curr_dir() -> str:
    """
    Returns the current working directory.
    """
    return os.getcwd()


# -------------------------------------------------------------------------
#
# Functions that return base directories as described in the XDG base directory
# specification.
#
# -------------------------------------------------------------------------
def get_user_home_dir() -> str:
    """
    Returns the user's home directory.
    """
    return str(Path.home())


def get_user_data_dir() -> str:
    """
    Returns a base directory in which to store user-specific application data.
    """
    if win():
        return get_env_var(
            "APPDATA", os.path.join(get_user_home_dir(), "AppData", "Roaming")
        )
    if "XDG_DATA_HOME" in os.environ:
        return os.environ["XDG_DATA_HOME"]
    return os.path.join(get_user_home_dir(), ".local", "share")


def get_user_config_dir() -> str:
    """
    Returns a base directory in which to store user-specific configuration settings.
    """
    if win():
        return get_user_data_dir()
    if "XDG_CONFIG_HOME" in os.environ:
        return os.environ["XDG_CONFIG_HOME"]
    return os.path.join(get_user_home_dir(), ".config")


def get_user_cache_dir() -> str:
    """
    Returns a base directory in which to store temporary cached data.
    """
    if win():
        return os.path.join(
            get_user_home_dir(), "AppData", "Local", "Microsoft", "Windows", "INetCache"
        )
    if "XDG_CACHE_HOME" in os.environ:
        return os.environ["XDG_CACHE_HOME"]
    return os.path.join(get_user_home_dir(), ".cache")
