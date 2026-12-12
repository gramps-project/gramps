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
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from xml.etree.ElementTree import ParseError
from xml.sax import SAXException

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ...const import USER_HOME, USER_PICTURES, USER_PLUGINS, VERSION
from ...utils.file import media_path, read_data_tree, settings_parser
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
