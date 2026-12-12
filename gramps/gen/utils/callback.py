#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2005  Donald N. Allingham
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
**Introduction**

Gramps is divided into two parts. The database code, that does not
require any particular GUI libraries, and the gtk-based UI code
that requires gtk and gnome libraries. The gtk-based code can use
the gobject signal support to manage callback signals but the database
code can not.

The module provides a subset of the signal mechanisms that are available
from the gobject framework. It enables the database code to use signals
to communicate events to any callback methods in either the database code
or the UI code.
"""

import sys
import traceback
import inspect
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Callable, Iterator

log = sys.stderr.write
_captured_errors: ContextVar[list[bool] | None] = ContextVar(
    "gramps_callback_errors", default=None
)


@contextmanager
def capture_callback_errors() -> Iterator[list[bool]]:
    """Observe callback failures without changing normal dispatch or diagnostics."""
    errors: list[bool] = []
    previous = _captured_errors.get()
    token = _captured_errors.set(errors)
    try:
        yield errors
    finally:
        _captured_errors.reset(token)
        if previous is not None:
            previous.extend(errors)


# -------------------------------------------------------------------------
#
# Callback signal support for non-gtk parts of Gramps
#
# -------------------------------------------------------------------------


class Callback:
    """
    Callback and signal support objects.

    **Declaring signals**

    Classes that want to emit signals need to inherit from the
    DBCallback class and ensure that its :meth:`__init__` method
    is called. They then need to declare the signals that they
    can emit and the types of each callbacks arguments. For
    example::

        class TestSignals(Callback):

            __signals__ = {
                      'test-signal' : (int, ),
                      'test-noarg'  : None
                     }

            def __init__(self):
                Callback.__init__(self)

    The type signature is a tuple of types or classes. The type
    checking code uses the isinstance method to check that the
    argument passed to the emit call is an instance of the type
    in the signature declaration.

    If the signal does not have an argument use None as the
    signature.

    The signals will be inherited by any subclasses. Duplicate
    signal names in subclasses are not alowed.


    **Emitting signals**

    Signals are emitted using the emit method. e.g.::

            def emit_signal(self):
                self.emit('test-signal', (1, ))

    The parameters are passed as a tuple so a single parameter
    must be passed as a 1 element tuple.

    **Connecting callbacks to signals**

    Attaching a callback to the signals is similar to the gtk
    connect methods. e.g.::

        # connect to a function.
        def fn(i):
            print 'got signal value = ', i

        t = TestSignals()
        t.connect('test-signal', fn)

        # connect to a bound method
        class C:

            def cb_func(self, i):
                print 'got class signal = ', 1

        r = R()
        t.connect('test-signal', r.cb_func)


    **Disconnecting callbacks**

    If you want to disconnect a callback from a signals you must remember the
    key returned from the connect call. This key can be passed to the disconnect
    method to remove the callback from the signals callback list.

    e.g.::

        t = TestSignals()

        # connect to a bound method
        class C:

            def cb_func(self, i):
                print 'got class signal = ', 1

        r = R()
        key = t.connect('test-signal', r.cb_func)

        ...

        t.disconnect(key)


    **Stopping and starting signals**

    Signals can be blocked on a per instance bassis or they can be blocked
    for all instances of the Callback class. :meth:`disable_signals` can
    be used to block the signals for a single instance and
    :meth:`disable_all_signals` can be used to block signals for the class:

    e.g.::


           class TestSignals(Callback):

            __signals__ = {
                      'test-signal' : (int, ),
                      'test-noarg'  : None
                     }

            def __init__(self):
                Callback.__init__(self)

            def emit_signal(self):
                self.emit('test-signal', (1, ))

            t = TestSignals()

            # block signals from instance t
            t.disable_signals()

            ...

            # unblock
            t.enable_signals()

            # block all signals
            Callback.disable_all_signals()

            ...

            # unblock all signals
            Callback.enable_all_signals()


    Any signals emitted whilst signals are blocked will be lost.


    **Debugging signal callbacks**


    To help with debugging the signals and callbacks you can turn on
    lots of logging information. To switch on logging for a single
    instance call :meth:`enable_logging`, to switch it off again call
    :meth:`disable_logging`. To switch on logging for all instance
    you can toggle Callback.__LOG_ALL to True.

    """

    # If this True no signals will be emitted from any instance of
    # any class derived from this class. This should be toggled using
    # the class methods, dissable_all_signals() and enable_all_signals().
    __BLOCK_ALL_SIGNALS = False
    __LOG_ALL = False

    def __init__(self) -> None:
        """Resolve inherited declarations once and index subscriptions by key."""
        self.__enable_logging = False
        self.__block_instance_signals = False
        self.__callback_map: dict[str, dict[int, Callable[..., object]]] = {}
        self.__connections: dict[int, str] = {}
        self.__signal_map: dict[str, tuple[type | tuple[type, ...], ...] | None] = {}
        self._current_key = 0
        self._current_signals: set[str] = set()
        for base in type(self).__mro__:
            for name, signature in vars(base).get("__signals__", {}).items():
                if name in self.__signal_map:
                    self._warn("Signal name clash: %s\n" % name)
                self.__signal_map[name] = signature
        if self.__LOG_ALL:
            self._log("registered signals: %s\n" % self.__signal_map)

    def connect(self, signal_name: str, callback: Callable[..., object]) -> int | None:
        """Return a unique subscription key, or None for an unknown signal."""
        if signal_name not in self.__signal_map:
            self._log(
                "Warning: attempt to connect to unknown signal: %s\n" % signal_name
            )
            return None
        if not callable(callback):
            self._warn("Badly formed entry in callback map.\n")
            return None
        self._current_key += 1
        key = self._current_key
        self.__callback_map.setdefault(signal_name, {})[key] = callback
        self.__connections[key] = signal_name
        self._log(
            "Connecting callback to signal: %s with key: %s\n" % (signal_name, key)
        )
        return key

    def disconnect(self, key: int | None) -> None:
        """Remove one subscription without disturbing neighbouring listeners."""
        if key is None:
            return
        signal_name = self.__connections.pop(key, None)
        if signal_name is None:
            return
        callbacks = self.__callback_map[signal_name]
        del callbacks[key]
        if not callbacks:
            del self.__callback_map[signal_name]
        self._log(
            "Disconnecting callback from signal: %s with key: %s\n" % (signal_name, key)
        )

    def disconnect_all(self) -> None:
        """Retire all keys, including pending callbacks on the dispatch stack."""
        self.__connections.clear()
        for callbacks in self.__callback_map.values():
            callbacks.clear()
        self.__callback_map.clear()

    def _signal_warning(self, signal_name: str, reason: str) -> None:
        """Locate a rejected emission without printing potentially private values."""
        frame = inspect.currentframe()
        try:
            caller = frame.f_back.f_back if frame and frame.f_back else None
            location = ""
            if caller:
                code = caller.f_code
                location = (
                    "         from: file: %s\n               line: %d\n               func: %s\n"
                    % (code.co_filename, caller.f_lineno, code.co_name)
                )
            self._warn("%s: %s\n%s" % (reason, signal_name, location))
        finally:
            del frame

    def emit(self, signal_name: str, args: tuple[object, ...] | None = ()) -> None:
        """Notify still-connected listeners in their original registration order."""
        if self.__BLOCK_ALL_SIGNALS or self.__block_instance_signals:
            return
        if signal_name not in self.__signal_map:
            self._signal_warning(signal_name, "Attempt to emit to unknown signal")
            return
        if signal_name in self._current_signals:
            self._signal_warning(signal_name, "Signal recursion blocked")
            return
        if args is None:
            args = ()
        if not isinstance(args, tuple):
            self._signal_warning(
                signal_name, "Signal emitted with argument that is not a tuple"
            )
            return
        expected = self.__signal_map[signal_name] or ()
        if len(args) != len(expected):
            self._signal_warning(
                signal_name, "Signal emitted with wrong number of args"
            )
            return
        for index, (value, kind) in enumerate(zip(args, expected)):
            if not isinstance(value, kind):
                self._signal_warning(
                    signal_name,
                    "Signal emitted with wrong argument type at index %d: %s instead of %s"
                    % (index, type(value), kind),
                )
                return
        callbacks = self.__callback_map.get(signal_name)
        if not callbacks:
            return
        self._current_signals.add(signal_name)
        try:
            self._log("emitting signal: %s\n" % signal_name)
            for key in tuple(callbacks):
                callback = callbacks.get(key)
                if callback is None:
                    continue
                self._log("Calling callback with key: %s\n" % key)
                try:
                    callback(*args)
                except Exception:
                    captured = _captured_errors.get()
                    if captured is not None:
                        captured.append(True)
                    self._warn(
                        "Exception occurred in callback function.\n%s"
                        % traceback.format_exc()
                    )
        finally:
            self._current_signals.remove(signal_name)

    def disable_signals(self) -> None:
        """Suppress future emissions on this instance."""
        self.__block_instance_signals = True

    def enable_signals(self) -> None:
        """Resume emissions without replaying suppressed signals."""
        self.__block_instance_signals = False

    def signals_enabled(self) -> bool:
        """Return the instance signal state without changing global suppression."""
        return not self.__block_instance_signals

    def disable_logging(self) -> None:
        """Disable instance-level dispatch tracing."""
        self.__enable_logging = False

    def enable_logging(self) -> None:
        """Enable instance-level dispatch tracing."""
        self.__enable_logging = True

    def _log(self, msg: str) -> None:
        """Report enabled trace messages."""
        if self.__LOG_ALL or self.__enable_logging:
            log("%s: %s" % (self.__class__.__name__, msg))

    def _warn(self, msg: str) -> None:
        """Report signal misuse irrespective of tracing preferences."""
        log("Warning: %s: %s" % (self.__class__.__name__, msg))

    @classmethod
    def log_all(cls, enable: bool) -> None:
        """Change tracing for all instances of this class."""
        cls.__LOG_ALL = enable

    @classmethod
    def disable_all_signals(cls) -> None:
        """Block emissions across instances."""
        cls.__BLOCK_ALL_SIGNALS = True

    @classmethod
    def enable_all_signals(cls) -> None:
        """Remove the class-wide emission block."""
        cls.__BLOCK_ALL_SIGNALS = False
