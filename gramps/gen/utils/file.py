#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2009       Gary Burton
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

"""
File and folder related utility functions
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
import os
import sys
import shutil
import stat
import tempfile
import hashlib
import logging
from http.client import HTTPMessage, HTTPResponse
from io import BytesIO
from ssl import SSLContext
from typing import IO, Protocol
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl
from xml.etree import ElementTree
from xml.sax import SAXException, handler, make_parser
from xml.sax.xmlreader import XMLReader

LOG = logging.getLogger(".gen.utils.file")

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..constfunc import win
from ..const import USER_HOME, USER_PICTURES, ENV, GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
#  Constants
#
# -------------------------------------------------------------------------
_NEW_NAME_PATTERN = "%s%sUntitled_%d.%s"


# -------------------------------------------------------------------------
#
#  Local XML readers
#
# -------------------------------------------------------------------------
class _SettingsHandler(handler.LexicalHandler):
    """Keep DTDs out of local preference and catalogue formats."""

    def startDTD(self, name: str, public_id: str | None, system_id: str | None) -> None:
        """Reject declarations before resolving or expanding any entity."""
        raise SAXException(_("Document type declarations are not allowed in settings."))


def settings_parser() -> XMLReader:
    """Create a separate local-only SAX reader for each settings document."""
    reader = make_parser()
    reader.setFeature(handler.feature_external_ges, False)
    reader.setFeature(handler.feature_external_pes, False)
    reader.setProperty(handler.property_lexical_handler, _SettingsHandler())
    return reader


# -------------------------------------------------------------------------
# _DataTreeBuilder
# -------------------------------------------------------------------------
class _DataTreeBuilder(ElementTree.TreeBuilder):
    """Build a local data tree without a DTD or entity definitions."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        """Stop before the parser processes the internal subset."""
        raise ElementTree.ParseError(
            _("Document type declarations are not allowed in this file.")
        )


def read_data_tree(filename: str) -> "ElementTree.ElementTree[ElementTree.Element]":
    """Read place formats or a KML layer, never a genealogy interchange file."""
    parser = ElementTree.XMLParser(target=_DataTreeBuilder())
    with open(filename, "rb") as source:
        return ElementTree.parse(source, parser=parser)


def parse_data_fragment(xml: str | bytes) -> ElementTree.Element:
    """Read a menu or toolbar fragment using the same local-data policy."""
    parser = ElementTree.XMLParser(target=_DataTreeBuilder())
    parser.feed(xml)
    return parser.close()


# -------------------------------------------------------------------------
# _ResourceRedirects
# -------------------------------------------------------------------------
class _ResourceRedirects(HTTPRedirectHandler):
    """Keep redirects on the web and never downgrade a secure transfer."""

    def __init__(self, hosts: frozenset[str] | None) -> None:
        """Optionally limit all hops to a particular package service."""
        self.hosts = hosts

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        """Check the next address before the opener issues a second request."""
        try:
            schemes = ("https",) if req.type == "https" else ("http", "https")
            _check_address(newurl, schemes, self.hosts)
        except ValueError:
            fp.close()
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_address(
    url: str, schemes: tuple[str, ...], hosts: frozenset[str] | None
) -> None:
    """Keep an explicit local file distinct from a network download."""
    address = urlsplit(url)
    if address.scheme == "file" and "file" in schemes and hosts is None:
        if address.netloc in ("", "localhost") and not address.path.startswith("//"):
            return
    elif address.scheme in schemes and address.hostname:
        if hosts is None or (
            address.scheme == "https"
            and address.hostname in hosts
            and address.username is None
            and address.port in (None, 443)
        ):
            return
    raise ValueError(_("The download address is not permitted."))


def open_resource(
    url: str,
    timeout: float,
    *,
    context: SSLContext | None = None,
    hosts: frozenset[str] | None = None,
) -> HTTPResponse | addinfourl:
    """Open an explicitly requested import, catalogue or package with verified TLS."""
    _check_address(url, ("https", "http", "ftp", "file"), hosts)
    opener = build_opener(_ResourceRedirects(hosts), HTTPSHandler(context=context))
    try:
        response: HTTPResponse | addinfourl = opener.open(url, timeout=timeout)
    except HTTPError as error:
        error.close()
        raise
    if response.getcode() not in (None, 200):
        response.close()
        raise OSError(_("The server did not return a complete file."))
    return response


def read_limited(source: IO[bytes] | HTTPResponse | addinfourl, limit: int) -> bytes:
    """Read a bounded body even when no length was supplied by the server."""
    length = getattr(source, "headers", {}).get("Content-Length")
    if length is not None and not 0 <= int(length) <= limit:
        raise ValueError(_("The file exceeds the download limit."))
    with BytesIO() as output:
        while chunk := source.read(min(1024 * 1024, limit + 1 - output.tell())):
            output.write(chunk)
            if output.tell() > limit:
                raise ValueError(_("The file exceeds the download limit."))
        if length is not None and output.tell() != int(length):
            raise OSError(_("The downloaded file is incomplete."))
        return output.getvalue()


def find_file(filename: str) -> str:
    """Return the supplied name only for an existing file."""
    # try the filename we got
    try:
        if os.path.isfile(filename):
            return filename
    except UnicodeError as err:
        LOG.error("Filename %s raised a Unicode Error %s.", repr(filename), err)

    LOG.debug("Filename %s not found.", repr(filename))
    return ""


def find_folder(filename: str) -> str:
    """Return the supplied name only for an existing directory."""
    # try the filename we got
    try:
        if os.path.isdir(filename):
            return filename
    except UnicodeError as err:
        LOG.error("Filename %s raised a Unicode Error %s", repr(filename), err)

    LOG.debug("Filename %s either not found or not a directory.", repr(filename))
    return ""


def get_new_filename(ext: str, folder: str = "~/") -> str:
    """Find the first available numbered filename in the selected folder."""
    ix = 1
    while os.path.isfile(
        os.path.expanduser(_NEW_NAME_PATTERN % (folder, os.path.sep, ix, ext))
    ):
        ix = ix + 1
    return os.path.expanduser(_NEW_NAME_PATTERN % (folder, os.path.sep, ix, ext))


def get_empty_tempdir(dirname: str) -> str:
    """Return path to TEMP_DIR/dirname, a guaranteed empty directory

    makes intervening directories if required
    fails if _file_ by that name already exists,
    or for inadequate permissions to delete dir/files or create dir(s)

    """
    dirpath = tempfile.mkdtemp(prefix="gramps-", suffix="-" + dirname)
    return dirpath


def rm_tempdir(path: str) -> None:
    """Remove a tempdir created with get_empty_tempdir"""
    parent, name = os.path.split(os.path.abspath(path))
    if (
        name.startswith("gramps-")
        and os.path.normcase(parent) == os.path.normcase(tempfile.gettempdir())
        and os.path.isdir(path)
        and not os.path.islink(path)
        and not getattr(os.lstat(path), "st_file_attributes", 0)
        & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        shutil.rmtree(path)


def relative_path(original: str, base: str) -> str:
    """
    Calculate the relative path from base to original, with base a directory,
    and original an absolute path
    On problems, original is returned unchanged
    """
    if not os.path.isdir(base):
        return original
    # original and base must be absolute paths
    if not os.path.isabs(base):
        return original
    if not os.path.isabs(original):
        return original
    original = os.path.normpath(original)
    base = os.path.normpath(base)

    # If the db_dir and obj_dir are on different drives (win only)
    # then there cannot be a relative path. Return original obj_path
    base_drive, base = os.path.splitdrive(base)
    orig_drive, orig_name = os.path.splitdrive(original)
    if base_drive.upper() != orig_drive.upper():
        return original

    # Starting from the filepath root, work out how much of the filepath is
    # shared by base and target.
    base_list = (base).split(os.sep)
    target_list = (orig_name).split(os.sep)
    # make sure '/home/person' and 'c:/home/person' both give
    #   list ['home', 'person']
    base_list = [_f for _f in base_list if _f]
    target_list = [_f for _f in target_list if _f]
    i = -1
    # base path is normcase (lower case on Windows) so compare target in lower
    # on Windows as well
    for i in range(min(len(base_list), len(target_list))):
        if win():
            if base_list[i].lower() != target_list[i].lower():
                break
        else:
            if base_list[i] != target_list[i]:
                break
    else:
        # if break did not happen we are here at end, and add 1.
        i += 1
    rel_list = [os.pardir] * (len(base_list) - i) + target_list[i:]
    return os.path.join(*rel_list)


def expand_path(path: str, normalize: bool = True) -> str:
    """
    Expand environment variables in a path
    Uses both the environment variables and the Gramps environment
    The expansion uses the str.format, e.g. "~/{GRAMPSHOME}/{VERSION}/filename.txt"
    We make the assumption that the user will not use a path that contain variable names
    (it is technically possible to use characters "{", "}" in  paths)
    """
    environment = dict(os.environ)
    environment.update(ENV)
    if not "GRAMPSHOME" in environment:
        environment["GRAMPSHOME"] = USER_HOME
    path = path.format(**environment)
    if normalize:
        path = os.path.normcase(os.path.normpath(os.path.abspath(path)))
    return path


# -------------------------------------------------------------------------
# _MediaLocation
# -------------------------------------------------------------------------
class _MediaLocation(Protocol):
    """The small database interface needed to resolve a media filename."""

    def get_mediapath(self) -> str | None:
        """Return the configured media directory, if present."""
        ...

    def get_save_path(self) -> str | None:
        """Return the tree directory for relative media paths."""
        ...


def media_path(db: _MediaLocation) -> str:
    """
    Given a database, return the mediapath to use as basedir for media
    """
    mpath = db.get_mediapath()
    return expand_media_path(mpath, db)


def expand_media_path(mpath: str | None, db: _MediaLocation) -> str:
    """
    Normalize a mediapath:
     - Relative mediapath are considered as relative to the database
     - Expand variables, see expand_path
     - Convert to absolute path
     - Convert slashes and case (on Windows)
    """
    # Use XDG pictures diectory if no media_path specified
    if mpath is None:
        mpath = os.path.abspath(USER_PICTURES)
    # Expand environment variables
    mpath = expand_path(mpath, False)
    # Relative mediapath are considered as relative to the database
    if not os.path.isabs(mpath):
        basepath = db.get_save_path()
        if not basepath:
            basepath = USER_HOME
        mpath = os.path.join(os.path.abspath(basepath), mpath)
    # Normalize path
    mpath = os.path.normcase(os.path.normpath(os.path.abspath(mpath)))
    return mpath


def media_path_full(db: _MediaLocation, filename: str) -> str:
    """
    Given a database and a filename of a media, return the media filename
    is full form, eg 'graves/tomb.png' becomes '/home/me/genea/graves/tomb.png
    """
    if filename.startswith(("http://", "https://")):
        return filename
    if os.path.isabs(filename):
        return filename
    mpath = media_path(db)
    return os.path.join(mpath, filename)


def search_for(name: str) -> int:
    """Look for a command in the current executable search path."""
    if name.startswith('"'):
        name = name.split('"')[1]
    else:
        name = name.split()[0]
    if win():
        for directory in os.get_exec_path():
            fname = os.path.join(directory, name)
            if os.access(fname, os.X_OK) and not os.path.isdir(fname):
                return 1
        if os.access(name, os.X_OK) and not os.path.isdir(name):
            return 1
    else:
        for i in os.environ["PATH"].split(":"):  # not win()
            fname = os.path.join(i, name)
            if os.access(fname, os.X_OK) and not os.path.isdir(fname):
                return 1
    return 0


def where_is(name: str) -> str:
    """This command is similar to the Linux "whereis -b file" command.
    It looks for an executable file (name) in the PATH python is using, as
    well as several likely other paths.  It returns the first file found,
    or an empty string if not found.
    """
    paths = dict.fromkeys(os.get_exec_path())
    if not win():
        for directory in (
            "/bin",
            "/usr/bin",
            "/usr/local/bin",
            "/opt/local/bin",
            "/opt/bin",
        ):
            paths.setdefault(directory, None)
    for directory in paths:
        fname = os.path.join(directory, name)
        if os.access(fname, os.X_OK) and not os.path.isdir(fname):
            return fname
    return ""


def create_checksum(full_path: str) -> str:
    """
    Create a md5 hash for the given file.
    """
    full_path = os.path.normpath(full_path)
    md5 = hashlib.md5(usedforsecurity=False)
    try:
        with open(full_path, "rb") as media_file:
            while True:
                buf = media_file.read(65536)
                if not buf:
                    break
                md5.update(buf)
        md5sum = md5.hexdigest()
    except IOError:
        md5sum = ""
    except UnicodeEncodeError:
        md5sum = ""
    return md5sum
