# -*- coding: utf-8 -*-

"""Unittest for utils.py"""

import unittest
from unittest.mock import Mock, patch

from ..utils import get_contrast_color, get_display_size, get_position_monitor


class Test_get_contrast_color(unittest.TestCase):
    def setUp(self) -> None:
        """Use the two extremes of the contrast scale."""
        self.black = (0, 0, 0)
        self.white = (1, 1, 1)

    def test_contrast_black_returns_white(self) -> None:
        """Use white on black."""
        contrast_color = get_contrast_color(self.black)
        self.assertEqual(
            contrast_color,
            self.white,
            "Contrasting color for black did not return white",
        )

    def test_contrast_white_returns_black(self) -> None:
        """Use black on white."""
        contrast_color = get_contrast_color(self.white)
        self.assertEqual(
            contrast_color,
            self.black,
            "Contrasting color for white did not return black",
        )


class DisplaySizeTest(unittest.TestCase):
    """Exercise window sizing without changing the system display."""

    def setUp(self) -> None:
        """Start with a display whose monitors are temporarily unavailable."""
        self.widget = Mock()
        self.display = self.widget.get_display.return_value
        self.display.get_n_monitors.return_value = 0
        screen = self.display.get_default_screen.return_value
        self.root = screen.get_root_window.return_value
        self.root.get_width.return_value = 1366
        self.root.get_height.return_value = 768

    def test_empty_display_uses_root(self) -> None:
        """A remote session can have a desktop but no enumerated monitors."""
        self.assertEqual(get_display_size(self.widget), (1366, 768))
        self.display.get_monitor.assert_not_called()

    def test_invalid_monitor_uses_root(self) -> None:
        """Ignore disconnected and uninitialised monitors."""
        self.display.get_n_monitors.return_value = 2
        empty = Mock()
        empty.get_geometry.return_value = Mock(width=0, height=900)
        self.display.get_monitor.side_effect = [None, empty]
        self.assertEqual(get_display_size(self.widget), (1366, 768))

    def test_disappearing_monitor_and_negative_offsets(self) -> None:
        """Measure surviving monitors across both sides of the origin."""
        left, right = Mock(), Mock()
        left.get_geometry.return_value = Mock(x=-1280, y=-200, width=1280, height=1024)
        right.get_geometry.return_value = Mock(x=0, y=0, width=1920, height=1080)
        self.display.get_n_monitors.return_value = 3
        self.display.get_monitor.side_effect = [left, None, right]
        self.assertEqual(get_display_size(self.widget), (3200, 1280))
        self.display.get_default_screen.assert_not_called()

    def test_unusable_root_or_missing_display(self) -> None:
        """Keep a usable fallback even without a native desktop."""
        self.root.get_width.return_value = 1
        self.assertEqual(get_display_size(self.widget), (1024, 768))
        with patch("gramps.gui.utils.Gdk") as gdk:
            gdk.Display.get_default.return_value = None
            self.assertEqual(get_display_size(None), (1024, 768))

    def test_reachable_position_on_secondary_monitor(self) -> None:
        """Allow an accessible title bar on a left-hand monitor, not in a gap."""
        self.display.get_n_monitors.return_value = 1
        monitor = self.display.get_monitor.return_value
        monitor.get_geometry.return_value = Mock(x=-1280, y=0, width=1280, height=800)
        self.assertIs(get_position_monitor(self.widget, -1100, 30, 700), monitor)
        self.assertIsNone(get_position_monitor(self.widget, 30, 30, 700))
        self.assertIsNone(get_position_monitor(self.widget, -10, 30, 700))
        self.assertIsNone(get_position_monitor(self.widget, -700, 800, 700))

    def test_invalid_native_positions(self) -> None:
        """Reject uninitialised Windows coordinates and arithmetic overflow."""
        for value in (-(2**31), -(2**31) - 3, 2**31):
            self.assertIsNone(get_position_monitor(self.widget, value, 10, 600))
            self.assertIsNone(get_position_monitor(self.widget, 10, value, 600))
        self.widget.get_display.assert_not_called()


if __name__ == "__main__":
    unittest.main()
