#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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

import unittest
from unittest.mock import patch

from ..callback import Callback, capture_callback_errors


class TestCallback(unittest.TestCase):
    def test_disconnecting_while_notifying(self) -> None:
        """Keep an adjacent listener and retire a pending one before its turn."""

        class Changes(Callback):
            """Simulate editors subscribed to a tree change."""

            __signals__ = {"changed": (str,)}

        source = Changes()
        events: list[str] = []

        def cb_once(value: str) -> None:
            """Remove two listeners and add another during delivery."""
            events.append("first:" + value)
            source.disconnect(once)
            source.disconnect(pending)
            source.connect("changed", events.append)

        def cb_middle(value: str) -> None:
            """Keep a subscription active through both rounds."""
            events.append("middle:" + value)

        once = source.connect("changed", cb_once)
        source.connect("changed", cb_middle)
        pending = source.connect("changed", events.append)
        source.emit("changed", ("one",))
        source.disconnect(once)
        source.emit("changed", ("two",))
        self.assertEqual(events, ["first:one", "middle:one", "middle:two", "two"])

    def test_disconnect_all_during_nested_emission(self) -> None:
        """Leave no stale listeners after a tree transition in a nested callback."""

        class Changes(Callback):
            """Model a write that can cause a nested tree change."""

            __signals__ = {"saved": None, "closed": None}

        source = Changes()
        events: list[str] = []

        def cb_close() -> None:
            """Rebind only after retiring both in-flight listener lists."""
            source.disconnect_all()
            source.connect("saved", cb_new)
            events.append("close")

        def cb_new() -> None:
            """Receive only the next explicit emission."""
            events.append("new")

        def cb_old() -> None:
            """Record any incorrectly delivered stale callback."""
            events.append("stale")

        def cb_saved() -> None:
            """Trigger the nested signal."""
            source.emit("closed")

        old = source.connect("saved", cb_saved)
        source.connect("saved", cb_old)
        source.connect("closed", cb_close)
        source.connect("closed", cb_old)
        source.emit("saved", None)
        source.disconnect(old)
        source.emit("saved")
        source.emit("closed")
        self.assertEqual(events, ["close", "new"])

    def test_invalid_arguments_do_not_expose_values(self) -> None:
        """Reject missing or malformed data without losing the next emission."""

        class Changes(Callback):
            """Declare one required argument."""

            __signals__ = {"row": (int,)}

        source = Changes()
        seen: list[int] = []
        source.connect("row", seen.append)
        with patch.object(source, "_warn") as warning:
            source.emit("row")
            source.emit("row", ("private fictional name",))
            source.emit("row", (12,))
            self.assertEqual(warning.call_count, 2)
            self.assertNotIn("private fictional name", str(warning.call_args_list))
        self.assertEqual(seen, [12])

    def test_scoped_error_observer(self) -> None:
        """Observers retain normal dispatch and do not leak past their scope."""

        class TestSignals(Callback):
            """A minimal source for a failing and a successful callback."""

            __signals__ = {"test-signal": (int,)}

        calls: list[int] = []

        def cb_failure(value: int) -> None:
            """Fail synchronously without stopping the remaining callbacks."""
            raise ValueError("Fictional callback failure")

        def cb_success(value: int) -> None:
            """Retain the successful native callback's side effect."""
            calls.append(value)

        signals = TestSignals()
        signals.connect("test-signal", cb_failure)
        signals.connect("test-signal", cb_success)
        with patch.object(signals, "_warn") as warning:
            with capture_callback_errors() as outer:
                with capture_callback_errors() as inner:
                    signals.emit("test-signal", (1,))
                self.assertEqual(inner, [True])
                self.assertEqual(outer, [True])
            signals.emit("test-signal", (2,))
            self.assertEqual(outer, [True])
            self.assertEqual(warning.call_count, 2)
        self.assertEqual(calls, [1, 2])

    def test_simple(self):
        class TestSignals(Callback):
            __signals__ = {"test-signal": (int,)}

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        t = TestSignals()
        t.connect("test-signal", fn)
        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

    def test_exception_catch(self):
        class TestSignals(Callback):
            __signals__ = {"test-signal": (int,)}

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        def borked(i):
            """
            This intentionally raises a NameError exception
            """
            with self.assertRaises(NameError):
                rubish.append(i)

        t = TestSignals()

        t.connect("test-signal", borked)
        t.connect("test-signal", fn)
        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

    def test_disconnect(self):
        class TestSignals(Callback):
            __signals__ = {"test-signal": (int,)}

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        t = TestSignals()
        key = t.connect("test-signal", fn)
        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

        t.disconnect(key)

        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "Callback not disconnected")
        self.assertEqual(rl[0], 1, "Callback not disconnected")

    def test_noargs(self):
        class TestSignals(Callback):
            __signals__ = {"test-noargs": None}

        rl = []

        def fn(r=rl):
            rl.append(1)

        t = TestSignals()
        t.connect("test-noargs", fn)
        t.emit("test-noargs")

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

    def test_no_callback(self):
        class TestSignals(Callback):
            __signals__ = {"test-noargs": None}

        t = TestSignals()
        t.emit("test-noargs")

    def test_subclassing(self):
        class TestSignals(Callback):
            __signals__ = {"test-signal": (int,)}

        class TestSignalsSubclass(TestSignals):
            __signals__ = {
                "test-sub-signal": (int,),
            }

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        t = TestSignalsSubclass()
        t.connect("test-signal", fn)
        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

        t.connect("test-sub-signal", fn)
        t.emit("test-sub-signal", (1,))

        self.assertEqual(len(rl), 2, "No subclass signal emitted")
        self.assertEqual(rl[1], 1, "Wrong argument received in subclass")

    def test_signal_block(self):
        class TestSignals(Callback):
            __signals__ = {"test-signal": (int,)}

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        t = TestSignals()
        t.connect("test-signal", fn)
        t.emit("test-signal", (1,))

        self.assertEqual(len(rl), 1, "No signal emitted")
        self.assertEqual(rl[0], 1, "Wrong argument received")

        Callback.disable_all_signals()
        t.emit("test-signal", (1,))
        self.assertEqual(len(rl), 1, "Signal emitted while class blocked")

        Callback.enable_all_signals()
        t.emit("test-signal", (1,))
        self.assertEqual(len(rl), 2, "Signals not class unblocked")

        t.disable_signals()
        t.emit("test-signal", (1,))
        self.assertEqual(len(rl), 2, "Signal emitted while instance blocked")

        t.enable_signals()
        t.emit("test-signal", (1,))
        self.assertEqual(len(rl), 3, "Signals not instance unblocked")

    def test_type_checking(self):
        class TestSignals(Callback):
            __signals__ = {
                "test-int": (int,),
                "test-list": (list,),
                "test-object": (object,),
                "test-str": (str,),
                "test-float": (float,),
                "test-dict": (dict,),
                "test-lots": (int, str, list, object, float),
            }

        rl = []

        def fn(i, r=rl):
            rl.append(i)

        t = TestSignals()
        t.connect("test-int", fn), t.emit("test-int", (1,))
        self.assertIsInstance(rl[0], int, "not int")

        t.connect("test-list", fn), t.emit("test-list", ([1, 2],))
        self.assertIsInstance(rl[1], list, "not list")

        t.connect("test-object", fn), t.emit("test-object", (t,))
        self.assertIsInstance(rl[2], object, "not object")

        t.connect("test-float", fn), t.emit("test-float", (2.3,))
        self.assertIsInstance(rl[3], float, "not float")

        t.connect("test-dict", fn), t.emit("test-dict", ({1: 2},))
        self.assertIsInstance(rl[4], dict, "not dict")

        rl = []

        def fn2(i, s, l, o, f, r=rl):
            rl.append(i)

        t.connect("test-lots", fn2), t.emit("test-lots", (1, "a", [1, 2], t, 1.2))
        self.assertIsInstance(rl[0], int, "not lots")

        # This should fail because the type of arg1 is wrong
        res = []

        def fn3(s, r=res):
            res.append(s)

        t._warn = fn3
        t.connect("test-lots", fn2), t.emit("test-lots", ("a", "a", [1, 2], t, 1.2))
        self.assertEqual(res[0][0:6], "Signal", "Type error not detected")

    def test_recursion_block(self):
        class TestSignals(Callback):
            __signals__ = {"test-recursion": (Callback,)}

        def fn(cb):
            cb.emit("test-recursion", (t,))

        res = []

        def fn2(s, r=res):
            res.append(s)

        t = TestSignals()
        t._warn = fn2
        t.connect("test-recursion", fn)

        try:
            t.emit("test-recursion", (t,))
        except RuntimeError:
            self.fail("signal recursion not blocked1.")

        self.assertEqual(res[0][0:6], "Signal", "signal recursion not blocked")

    def test_multisignal_recursion_block(self):
        class TestSignals(Callback):
            __signals__ = {
                "test-top": (Callback,),
                "test-middle": (Callback,),
                "test-bottom": (Callback,),
            }

        def top(cb):
            cb.emit("test-middle", (t,))

        def middle(cb):
            cb.emit("test-bottom", (t,))

        def bottom(cb):
            cb.emit("test-top", (t,))

        res = []

        def fn2(s, r=res):
            res.append(s)

        t = TestSignals()
        t._warn = fn2
        t.connect("test-top", top)
        t.connect("test-middle", middle)
        t.connect("test-bottom", bottom)

        try:
            t.emit("test-top", (t,))
        except RuntimeError:
            self.fail("multisignal recursion not blocked1.")

        self.assertEqual(res[0][0:6], "Signal", "multisignal recursion not blocked")


if __name__ == "__main__":
    unittest.main()
