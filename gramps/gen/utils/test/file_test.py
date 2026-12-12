#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007-2009  B. Malengier
# Copyright (C) 2009  Swoon on bug tracker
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
File tests.
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import os
import sys
from http.client import HTTPMessage
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.request import Request
from urllib.response import addinfo
from xml.etree.ElementTree import ParseError
from xml.sax import SAXException

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ...const import USER_HOME, USER_PICTURES, USER_PLUGINS, VERSION
from ... import mime
from ...utils.file import (
    _ResourceRedirects,
    media_path,
    open_resource,
    read_data_tree,
    read_limited,
    settings_parser,
)
from ...db.utils import make_database


# -------------------------------------------------------------------------
#
# FileTest class
#
# -------------------------------------------------------------------------
class FileTest(unittest.TestCase):
    """
    File tests.
    """

    def test_native_media_type_lookup(self) -> None:
        """Preserve the native MIME contract for local extensions and links."""
        self.assertEqual(mime.get_type("Fictional.gramps"), "application/x-gramps-xml")
        self.assertTrue(mime.is_image_type(mime.get_type("Fictional.png")))
        self.assertFalse(mime.is_valid_type("x-directory/normal"))
        self.assertFalse(
            mime.is_image_type(mime.get_type("https://example.invalid/remote.jpg"))
        )

    @unittest.skipUnless(sys.platform == "win32", "Requires the Windows MIME adapter")
    def test_registry_lookup_releases_handles_on_failure(self) -> None:
        """Every successful open must be paired with close after a read error."""
        from ...mime import _winmime

        root, section, key = MagicMock(), MagicMock(), MagicMock()
        with (
            patch.object(_winmime, "ConnectRegistry", return_value=root),
            patch.object(_winmime, "OpenKey", side_effect=[section, key]),
            patch.object(_winmime, "QueryValueEx", side_effect=OSError),
        ):
            self.assertEqual(_winmime._get_extension("application/rtf"), ".rtf")
        for handle in (key, section, root):
            handle.__exit__.assert_called_once()
        with (
            patch.object(_winmime, "ConnectRegistry", return_value=root),
            patch.object(_winmime, "QueryValue", side_effect=OSError),
        ):
            self.assertIsNone(_winmime._get_prog_id(".fictional"))
        self.assertEqual(root.__exit__.call_count, 2)
        self.assertEqual(
            _winmime.get_type(file="Example.gramps"), "application/x-gramps-xml"
        )

    def test_local_readers_accept_escaped_data_but_reject_dtds(self) -> None:
        """Recognise declarations at the XML level, including UTF-16 encoded data."""
        with tempfile.TemporaryDirectory() as folder:
            filename = Path(folder, "fictional.xml")
            for encoding in ("utf-8", "utf-16"):
                with self.subTest(encoding=encoding):
                    content = "<data><!-- <!DOCTYPE data> -->A &amp; B</data>".encode(
                        encoding
                    )
                    settings_parser().parse(BytesIO(content))
                    filename.write_bytes(content)
                    self.assertEqual(
                        read_data_tree(str(filename)).getroot().text, "A & B"
                    )
                    declaration = "<!DOCTYPE data [<!ENTITY sample 'Fictional'>]><data>&sample;</data>".encode(
                        encoding
                    )
                    with self.assertRaises(SAXException):
                        settings_parser().parse(BytesIO(declaration))
                    filename.write_bytes(declaration)
                    with self.assertRaises(ParseError):
                        read_data_tree(str(filename))

    def test_transfers_reject_short_and_oversized_bodies(self) -> None:
        """A partial response cannot be used as a complete catalogue or package."""
        self.assertEqual(read_limited(BytesIO(b"data"), 4), b"data")
        with self.assertRaises(ValueError):
            read_limited(BytesIO(b"extra"), 4)
        headers = HTTPMessage()
        headers["Content-Length"] = "5"
        with addinfo(BytesIO(b"data"), headers) as stream, self.assertRaises(OSError):
            read_limited(stream, 5)

    def test_redirect_policy_keeps_secure_package_sources(self) -> None:
        """Reject source changes before any network or local file read."""
        origin = Request("https://fictional.invalid/package")
        hosts = frozenset({"fictional.invalid"})
        redirects = _ResourceRedirects(hosts)
        for target in (
            "http://fictional.invalid/file",
            "https://other.invalid/file",
            "file:///file",
        ):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    open_resource(target, 1, hosts=hosts)
                stream = BytesIO()
                with self.assertRaises(ValueError):
                    redirects.redirect_request(
                        origin, stream, 302, "", HTTPMessage(), target
                    )
                self.assertTrue(stream.closed)
        with BytesIO() as stream:
            result = redirects.redirect_request(
                origin,
                stream,
                302,
                "",
                HTTPMessage(),
                "https://fictional.invalid/archive",
            )
            self.assertIsNotNone(result)

    def test_mediapath(self):
        """
        Test media path variables.
        """
        with tempfile.TemporaryDirectory() as tmpdirname:
            # Create database
            db = make_database("sqlite")
            old_env = None
            try:
                path = os.path.join(tmpdirname, "utils_file_test")
                os.makedirs(path)
                db.load(path)

                # Test without db.mediapath set
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(os.path.normpath(os.path.abspath(USER_PICTURES))),
                )

                # Test with absolute db.mediapath
                db.set_mediapath(os.path.abspath(USER_HOME) + "/test_abs")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(os.path.abspath(USER_HOME + "/test_abs"))
                    ),
                )

                # Test with relative db.mediapath
                db.set_mediapath("test_rel")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(
                            os.path.abspath(tmpdirname + "/utils_file_test/test_rel")
                        )
                    ),
                )

                # Test with environment variable
                db.set_mediapath("/test/{VERSION}/test_var")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(
                            os.path.abspath("/test/" + VERSION + "/test_var")
                        )
                    ),
                )
                db.set_mediapath("{USER_PLUGINS}/test_var")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(os.path.abspath(USER_PLUGINS + "/test_var"))
                    ),
                )
                db.set_mediapath("{VERSION}/test_var")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(
                            os.path.abspath(
                                tmpdirname + "/utils_file_test/" + VERSION + "/test_var"
                            )
                        )
                    ),
                )

                # Test with $GRAMPSHOME environment variable not set
                old_env = os.environ.copy()
                if "GRAMPSHOME" in os.environ:
                    del os.environ["GRAMPSHOME"]
                db.set_mediapath("{GRAMPSHOME}/test_var")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(os.path.abspath(USER_HOME + "/test_var"))
                    ),
                )

                # Test with $GRAMPSHOME environment variable set
                os.environ["GRAMPSHOME"] = "/this/is/a/test"
                db.set_mediapath("{GRAMPSHOME}/test_var")
                self.assertEqual(
                    media_path(db),
                    os.path.normcase(
                        os.path.normpath(os.path.abspath("/this/is/a/test/test_var"))
                    ),
                )

            finally:
                # Restore environment
                if old_env:
                    os.environ = old_env
                # close db so that temporary directory can be removed
                db.close()
                db = None


# -------------------------------------------------------------------------
#
# main
#
# -------------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()
