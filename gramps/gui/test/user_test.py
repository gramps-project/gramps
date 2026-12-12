# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2013 Vassilii Khachaturov <vassilii@tarunz.org>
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

"""Unittest for user.py"""

import unittest
from unittest.mock import Mock, patch
from gi.repository import Gtk
from .. import user
from ..dialog import QuestionDialog2, QuestionDialog3
from ..utils import ProgressMeter


class TestUser:
    TITLE = "Testing prompt"
    MSG = "Choices are hard. Nevertheless, please choose!"
    ACCEPT = "To be"
    REJECT = "Not to be"


class TestUser_prompt(unittest.TestCase):
    def setUp(self):
        self.user = user.User()

    def test_prompt_runs_QuestionDialog2(self):
        with patch("gramps.gui.user.QuestionDialog2") as MockQD:
            self.user.prompt(
                TestUser.TITLE,
                TestUser.MSG,
                TestUser.ACCEPT,
                TestUser.REJECT,
                parent=None,
            )
        MockQD.assert_called_once_with(
            TestUser.TITLE, TestUser.MSG, TestUser.ACCEPT, TestUser.REJECT, parent=None
        )
        MockQD.return_value.run.assert_called_once_with()

    @unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_progress_pass_changes_and_cancellation(self) -> None:
        """Reset equal passes, handle unknown totals and preserve cancellation."""
        title = "Fictional <tree> & " + "name" * 28
        progress = ProgressMeter(title, can_cancel=True, message_area=True)
        self.addCleanup(progress.close)
        dialog = getattr(progress, "_ProgressMeter__dialog")
        bar = getattr(progress, "_ProgressMeter__pbar")
        self.assertEqual(bar.get_accessible().get_name(), title)
        progress.set_pass("Searching", 0, ProgressMeter.MODE_ACTIVITY)
        self.assertFalse(bar.get_show_text())
        self.assertFalse(progress.step())
        for heading in ("First", "Second"):
            progress.set_pass(heading, 2)
            self.assertEqual(bar.get_fraction(), 0.0)
            self.assertEqual(bar.get_accessible().get_description(), heading)
            self.assertFalse(progress.step())
            self.assertAlmostEqual(bar.get_fraction(), 0.5)
        self.assertLessEqual(dialog.get_preferred_width()[0], 320)
        self.assertLessEqual(dialog.get_preferred_height_for_width(320)[1], 600)
        progress.handle_cancel()
        progress.set_pass("Too late", 5)
        self.assertTrue(progress.step())
        self.assertNotEqual(bar.get_accessible().get_description(), "Too late")
        progress.close()

    @unittest.skipUnless(Gtk.init_check()[0], "A GTK display is required")
    def test_confirmation_keyboard_choice_and_description(self) -> None:
        """Expose consequences, wrap long choices and focus a non-destructive button."""
        for dialog_class, choice in (
            (QuestionDialog2, "no"),
            (QuestionDialog3, "cancelbutton"),
        ):
            with self.subTest(dialog=dialog_class.__name__):
                title = "Fictional <tree> & " + "record" * 20
                dialog = dialog_class(
                    title, "<b>Keep a copy</b>", "Proceed " * 14, "Stop"
                )
                try:
                    selected = dialog.xml.get_object(choice)
                    self.assertIs(dialog.top.get_default_widget(), selected)
                    self.assertIs(dialog.top.get_focus(), selected)
                    accessible = dialog.top.get_accessible()
                    self.assertEqual(accessible.get_name(), title)
                    self.assertEqual(accessible.get_description(), "Keep a copy")
                    self.assertTrue(dialog.xml.get_object("qd_label2").get_selectable())
                    self.assertLessEqual(dialog.top.get_preferred_width()[0], 320)
                    self.assertLessEqual(
                        dialog.top.get_preferred_height_for_width(320)[1], 600
                    )
                finally:
                    dialog.top.destroy()


class TestUser_init_accepts_uistate(unittest.TestCase):
    def test(self):
        user.User(uistate=None)


if __name__ == "__main__":
    unittest.main()
