#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2009       Brian G. Matherly
# Copyright (C) 2009       Gary Burton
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
Provide the management of databases from CLI. This includes opening, renaming,
creating, and deleting of databases.
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
from http.client import HTTPException
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import url2pathname

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.plug import BasePluginManager
from gramps.gen.plug._import import ImportPlugin
from gramps.gen.user import UserBase
from gramps.gen.utils.file import open_resource
from gramps.gen.config import config
from gramps.gen.constfunc import win
from gramps.gen.db.dbconst import DBLOGNAME, DBBACKEND, DBMODE_R, NAME_FILE
from gramps.gen.db.utils import TreeRemoval, make_database, get_dbid_from_path
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
LOG = logging.getLogger(".clidbman")
_LOG = logging.getLogger(DBLOGNAME)

# -------------------------------------------------------------------------
#
# constants
#
# -------------------------------------------------------------------------
DEFAULT_TITLE = _("Family Tree")
META_NAME = "meta_data.db"
UNAVAILABLE = _("Unavailable")


# -------------------------------------------------------------------------
#
# functions
#
# -------------------------------------------------------------------------
def _errordialog(title: str, errormessage: str) -> None:
    """
    Show the error. A title for the error and an errormessage
    """
    print(
        _("ERROR: %(title)s \n       %(message)s")
        % {"title": title, "message": errormessage},
        file=sys.stderr,
    )
    sys.exit(1)


# -------------------------------------------------------------------------
#
# CLIDbManager
#
# -------------------------------------------------------------------------
class CLIDbManager:
    """
    Database manager without GTK functionality, allows users to create and
    open databases
    """

    IND_NAME = 0
    IND_PATH = 1
    IND_PATH_NAMEFILE = 2
    IND_TVAL_STR = 3
    IND_TVAL = 4
    IND_USE_ICON_BOOL = 5
    IND_STOCK_ID = 6

    ICON_NONE = 0
    ICON_RECOVERY = 1
    ICON_LOCK = 2
    ICON_OPEN = 3

    ICON_MAP: dict[int, str | None] = {
        ICON_NONE: None,
        ICON_RECOVERY: None,
        ICON_LOCK: None,
        ICON_OPEN: None,
    }

    ERROR = _errordialog

    def __init__(self, dbstate):
        self.dbstate = dbstate
        self.msg = None

        if dbstate and dbstate.is_open():
            self.active = dbstate.db.get_save_path()
        else:
            self.active = None

        self.current_names = []
        if dbstate:
            self._populate_cli()

    def empty(self, val):
        """
        Callback that does nothing
        """
        pass

    def get_dbdir_summary(self, dirpath, name):
        """
        dirpath: full path to database
        name: proper name of family tree

        Returns dictionary of summary item.
        Should include at least, if possible:

        _("Path")
        _("Family Tree")
        _("Last accessed")
        _("Database")
        _("Locked?")

        and these details:

        _("Number of people")
        _("Version")
        _("Schema version")
        """
        dbid = get_dbid_from_path(dirpath)
        try:
            database = make_database(dbid)
            if dbid == "sqlite":
                database.load(dirpath, mode=DBMODE_R, update=False)
            else:
                database.load(dirpath, None, update=False)
            try:
                retval = database.get_summary()
            finally:
                database.close(update=False)
        except Exception as msg:
            retval = {_("Unavailable"): str(msg)[:74] + "..."}
        retval.update(
            {
                _("Family Tree"): name,
                _("Path"): dirpath,
                _("Database"): self.get_backend_name_from_dbid(dbid),
                _("Last accessed"): time_val(dirpath)[1],
                _("Locked?"): False,
            }
        )
        return retval

    def get_backend_name_from_dbid(self, dbid):
        pmgr = BasePluginManager.get_instance()
        for plugin in pmgr.get_reg_databases():
            if plugin.id == dbid:
                return plugin._name
        return UNAVAILABLE

    def print_family_tree_summaries(self, database_names=None):
        """
        Prints a detailed list of the known family trees.
        """
        print(_("Gramps Family Trees:"))
        for item in self.current_names:
            (
                name,
                dirpath,
                path_name,
                last,
                tval,
                enable,
                stock_id,
                backend_type,
            ) = item
            if database_names is None or any(
                [
                    (re.match("^" + dbname + "$", name) or dbname == name)
                    for dbname in database_names
                ]
            ):
                summary = self.get_dbdir_summary(dirpath, name)
                print(_('Family Tree "%s":') % summary[_("Family Tree")])
                for item in sorted(summary):
                    if item != "Family Tree":
                        # Translators: needed for French, ignore otherwise
                        print(
                            "   "
                            + _("%(str1)s: %(str2)s")
                            % {"str1": item, "str2": summary[item]}
                        )

    def family_tree_summary(self, database_names=None):
        """
        Return a list of dictionaries of the known family trees.
        """
        # make the default directory if it does not exist
        summary_list = []
        for item in self.current_names:
            (
                name,
                dirpath,
                path_name,
                last,
                tval,
                enable,
                stock_id,
                backend_type,
            ) = item
            if database_names is None or any(
                [
                    (re.match("^" + dbname + "$", name) or dbname == name)
                    for dbname in database_names
                ]
            ):
                retval = self.get_dbdir_summary(dirpath, name)
                summary_list.append(retval)
        return summary_list

    def _populate_cli(self):
        """
        Get the list of current names in the database dir
        """
        # make the default directory if it does not exist
        dbdir = os.path.expanduser(config.get("database.path"))
        db_ok = make_dbdir(dbdir)

        self.current_names = []
        if db_ok:
            for dpath in os.listdir(dbdir):
                dirpath = os.path.join(dbdir, dpath)
                path_name = os.path.join(dirpath, NAME_FILE)
                backend_type = get_dbid_from_path(dirpath)
                if os.path.isfile(path_name):
                    with open(path_name, "r", encoding="utf8") as file:
                        name = file.readline().strip()

                    tval, last = time_val(dirpath)
                    enable, stock_id = self.icon_values(
                        dirpath, self.active, self.dbstate.is_open()
                    )

                    self.current_names.append(
                        (
                            name,
                            os.path.join(dbdir, dpath),
                            path_name,
                            last,
                            tval,
                            enable,
                            stock_id,
                            backend_type,
                        )
                    )

        self.current_names.sort()

    def get_family_tree_path(self, name):
        """
        Given a name, return None if name not existing or the path to the
        database if it is a known database name.
        """
        for data in self.current_names:
            if data[0] == name:
                return data[1]
        return None

    def family_tree_list(self):
        """
        Return a list of name, dirname of the known family trees
        """
        lst = [(x[0], x[1]) for x in self.current_names]
        return lst

    def __start_cursor(self, msg):
        """
        Do needed things to start import visually, eg busy cursor
        """
        print(_("Starting Import, %s") % msg)

    def __end_cursor(self):
        """
        Set end of a busy cursor
        """
        print(_("Import finished..."))

    def create_new_db_cli(self, title=None, create_db=True, dbid=None):
        """
        Create a new database.
        """
        new_path = find_next_db_dir()

        os.mkdir(new_path)
        path_name = os.path.join(new_path, NAME_FILE)

        if title is None:
            name_list = [name[0] for name in self.current_names]
            title = find_next_db_name(name_list)

        with open(path_name, "w", encoding="utf8") as name_file:
            name_file.write(title)

        if create_db:
            if dbid is None:
                dbid = config.get("database.backend")
            newdb = make_database(dbid)

        backend_path = os.path.join(new_path, DBBACKEND)
        with open(backend_path, "w", encoding="utf8") as backend_file:
            backend_file.write(dbid)

        tval, last = time_val(new_path)

        self.current_names.append(
            (title, new_path, path_name, last, tval, False, "", dbid)
        )
        return new_path, title

    def _create_new_db(self, title=None, dbid=None, edit_entry=False):
        """
        Create a new database, do extra stuff needed
        """
        return self.create_new_db_cli(title, dbid=dbid)

    def import_new_db(
        self, filename: str, user: UserBase
    ) -> tuple[str | None, str | None]:
        """
        Attempt to import the provided file into a new database.
        A new database will only be created if an appropriate importer was
        found.

        :param filename: a fully-qualified path, filename, and
                         extension to open.

        :param user: a :class:`.cli.user.User` or :class:`.gui.user.User`
                     instance for managing user interaction.

        :returns: A tuple of (new_path, name) for the new database
                  or (None, None) if no import was performed.
        """
        remote = None
        if not os.path.isfile(filename):
            try:
                url = urlparse(filename)
            except ValueError:
                return None, None
            if url.scheme == "file" and url.netloc in ("", "localhost"):
                filename = url2pathname(url.path)
                if not os.path.isfile(filename):
                    return None, None
            elif url.scheme in ("http", "https", "ftp") and url.hostname:
                remote, filename = filename, url.path
            else:
                return None, None
        name, extension = os.path.splitext(os.path.basename(filename))
        for plugin in BasePluginManager.get_instance().get_import_plugins():
            if extension[1:].lower() != plugin.get_extension():
                continue
            if remote is None:
                return self._import_source(filename, name, plugin, user)
            with tempfile.TemporaryDirectory(prefix="gramps-import-") as folder:
                staged = os.path.join(folder, "input" + extension)
                try:
                    with (
                        open_resource(remote, timeout=30) as source,
                        open(staged, "xb") as output,
                    ):
                        length = source.headers.get("Content-Length")
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                        size = output.tell()
                        if not size or (length is not None and int(length) != size):
                            raise OSError
                except (ValueError, OSError, HTTPException):
                    user.notify_error(
                        _("Could not download the import file"),
                        _("Check the address and connection. No tree was created."),
                    )
                    return None, None
                return self._import_source(staged, name, plugin, user)
        return None, None

    def _import_source(
        self, filename: str, name: str, plugin: ImportPlugin, user: UserBase
    ) -> tuple[str | None, str | None]:
        """Release the database and progress indicator even when an importer fails."""
        dbid = config.get("database.backend")
        importer = plugin.get_import_function()
        new_path, name = self._create_new_db(name, dbid=dbid, edit_entry=False)
        self.__start_cursor(_("Importing data..."))
        try:
            database = make_database(dbid)
            database.load(new_path, user.callback)
            try:
                result = importer(database, filename, user)
            finally:
                database.close()
        finally:
            self.__end_cursor()
        if result is False:
            return None, None
        return new_path, name

    def is_locked(self, dbpath):
        """
        Application-level database locking is disabled; always returns False.
        """
        return False

    def needs_recovery(self, dbpath):
        """
        Returns True if the database in dirpath needs recovery
        """
        if os.path.isfile(os.path.join(dbpath, "need_recover")):
            return True
        return False

    def backend_unavailable(self, dbpath):
        """
        Returns True if the database in dirpath has an unavailable backend
        """
        dbid = get_dbid_from_path(dbpath)
        return self.get_backend_name_from_dbid(dbid) == UNAVAILABLE

    def remove_database(self, dbname: str, user: UserBase | None = None) -> None:
        """Confirm each complete name match and remove only that catalogue entry."""
        try:
            pattern = re.compile(dbname)
            targets = []
            with os.scandir(os.path.expanduser(config.get("database.path"))) as entries:
                for entry in entries:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    target = TreeRemoval.capture(entry.path)
                    name = target.name
                    if name and (name == dbname or pattern.fullmatch(name)):
                        targets.append(target)
        except (OSError, UnicodeError, re.error) as error:
            CLIDbManager.ERROR(_("Could not select Family Trees"), str(error))
            return
        if not targets:
            CLIDbManager.ERROR(
                _("Family Tree not found"),
                _("No matching Family Tree found: '%s'") % dbname,
            )
            return
        for target in targets:
            if user is None or user.prompt(
                _("Remove family tree warning"),
                _("Are you sure you want to remove " 'the family tree named\n"%s"?')
                % target.name,
                _("yes"),
                _("no"),
                default_label=_("no"),
            ):
                try:
                    if self.dbstate and self.dbstate.is_open():
                        active = self.dbstate.db.get_save_path()
                        if active and Path(active).samefile(target.folder):
                            raise OSError(
                                _("Close the Family Tree before removing it.")
                            )
                    target.remove()
                except (OSError, UnicodeError) as error:
                    CLIDbManager.ERROR(_("Could not delete Family Tree"), str(error))
                    return

    def rename_database(
        self, filepath: str, new_text: str
    ) -> tuple[str | None, str | None]:
        """
        Atomically replace the tree name without truncating the current file.

        Returns old_name, new_name if success, None, None if no success
        """
        temporary_path = None
        temporary_fd = None
        try:
            with open(filepath, "r", encoding="utf8") as name_file:
                old_text = name_file.readline().strip()
            original_mode = stat.S_IMODE(os.stat(filepath).st_mode)
            temporary_fd, temporary_path = tempfile.mkstemp(
                prefix=f".{os.path.basename(filepath)}.",
                suffix=".tmp",
                dir=os.path.dirname(os.path.abspath(filepath)),
            )
            with os.fdopen(temporary_fd, "w", encoding="utf8") as name_file:
                temporary_fd = None
                name_file.write(new_text)
                name_file.flush()
                os.fsync(name_file.fileno())
            os.chmod(temporary_path, original_mode)
            os.replace(temporary_path, filepath)
            temporary_path = None
        except (OSError, IOError) as msg:
            if temporary_fd is not None:
                os.close(temporary_fd)
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    LOG.warning(
                        "Could not remove incomplete Family Tree rename file %s",
                        temporary_path,
                        exc_info=True,
                    )
            CLIDbManager.ERROR(_("Could not rename Family Tree"), str(msg))
            return None, None
        return old_text, new_text

    def break_lock(self, dbpath):
        """
        Breaks the lock on a database
        """
        if os.path.exists(os.path.join(dbpath, "lock")):
            os.unlink(os.path.join(dbpath, "lock"))

    def icon_values(self, dirpath, active, is_open):
        """
        If the directory path is the active path, then return values
        that indicate to use the icon, and which icon to use.
        """
        if os.path.isfile(os.path.join(dirpath, "need_recover")):
            return (True, self.ICON_MAP[self.ICON_RECOVERY])
        elif dirpath == active and is_open:
            return (True, self.ICON_MAP[self.ICON_OPEN])
        else:
            return (False, self.ICON_MAP[self.ICON_NONE])


def make_dbdir(dbdir):
    """
    Create the default database directory, as defined by dbdir
    """
    try:
        if not os.path.isdir(dbdir):
            os.makedirs(dbdir)
    except (IOError, OSError) as msg:
        LOG.error(
            _(
                "\nERROR: Wrong database path in Edit Menu->Preferences.\n"
                "Open preferences and set correct database path.\n\n"
                "Details: Could not make database directory:\n    %s\n\n"
            ),
            str(msg),
        )
        return False
    return True


def find_next_db_name(name_list):
    """
    Scan the name list, looking for names that do not yet exist.
    Use the DEFAULT_TITLE as the basis for the database name.
    """
    i = 1
    while True:
        title = "%s %d" % (DEFAULT_TITLE, i)
        if title not in name_list:
            return title
        i += 1


def find_next_db_dir():
    """
    Searches the default directory for the first available default
    database name. Base the name off the current time. In all actuality,
    the first should be valid.
    """
    while True:
        base = "%x" % int(time.time())
        dbdir = os.path.expanduser(config.get("database.path"))
        new_path = os.path.join(dbdir, base)
        if not os.path.isdir(new_path):
            break
    return new_path


def time_val(dirpath):
    """
    Return the last modified time of the database. We do this by looking
    at the modification time of the meta db file. If this file does not
    exist, we indicate that database as never modified.
    """
    meta = os.path.join(dirpath, META_NAME)
    if os.path.isfile(meta):
        tval = os.stat(meta)[9]
        # This gives creation date in Windows, but correct date in Linux
        if win():
            # Try to use last modified date instead in Windows
            # and check that it is later than the creation date.
            tval_mod = os.stat(meta)[8]
            if tval_mod > tval:
                tval = tval_mod
        last = time.strftime("%x %X", time.localtime(tval))
    else:
        tval = 0
        last = _("Never")
    return (tval, last)


def find_locker_name(dirpath):
    """
    Opens the lock file if it exists, reads the contexts which is "USERNAME"
    and returns the contents, with correct string before "USERNAME",
    so the message can be printed with correct locale.
    If a file is encountered with errors, we return 'Unknown'
    This data can eg be displayed in the time column of the manager
    """
    try:
        fname = os.path.join(dirpath, "lock")
        with open(fname, "r", encoding="utf8") as ifile:
            username = ifile.read().strip()
            # feature request 2356: avoid genitive form
            last = _("Locked by %s") % username
    except (OSError, IOError, UnicodeDecodeError):
        last = _("Unknown")
    return last
