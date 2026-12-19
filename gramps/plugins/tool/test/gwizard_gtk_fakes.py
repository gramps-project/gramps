#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Kevin White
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
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#

"""Shared GTK test doubles for the GWizard tool tests.

The GWizard dialogs subclass Gtk classes and build widgets, which needs a
display.  These lightweight fakes stand in for the few widgets the tests
inspect.  Every GWizard test module calls :func:`install` *before* importing
a GWizard module (so the dialog classes subclass the fakes) and again in
``setUpModule``, and :func:`uninstall` at the end of the module and in
``tearDownModule``, so the real ``Gtk`` module is not left patched for other
Gramps tests in the same run (test discovery imports every module first).

This module is not named ``*_test.py`` and so is not collected as a test.
"""

# The fakes copy GTK's method names and signatures, so most methods have no
# docstring and some ignore their arguments.

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations
import importlib.util
import sys
from typing import Any
from unittest.mock import MagicMock

# ------------------------------------------------------------
#
# Fake widgets
#
# ------------------------------------------------------------


# ------------------------------------------------------------
#
# _LenientMeta
#
# ------------------------------------------------------------
class _LenientMeta(type):
    """Let ``Gtk.X.new_*(...)`` style constructors build the fake."""

    def __getattr__(cls, name: str) -> Any:
        """Return a constructor for any ``new*`` class method."""
        if name.startswith("new"):
            return lambda *args, **kwargs: cls()
        raise AttributeError(name)


# ------------------------------------------------------------
#
# _Lenient
#
# ------------------------------------------------------------
class _Lenient(metaclass=_LenientMeta):
    """Answer any widget method the fake does not define with a MagicMock.

    The fakes model only what the tests inspect (labels, sizes, combo
    choices). Every other GTK call a dialog makes, such as ``set_relief`` or
    ``get_style_context().add_class``, returns a recorded MagicMock, so a
    dialog that uses one more widget method does not break the tests.
    """

    def __getattr__(self, name: str) -> Any:
        """Return a remembered MagicMock for any widget method not defined here."""
        if name.startswith("__"):
            raise AttributeError(name)
        value = MagicMock(name="%s.%s" % (type(self).__name__, name))
        object.__setattr__(self, name, value)
        return value


# ------------------------------------------------------------
#
# _FakeDialog
#
# ------------------------------------------------------------
class _FakeDialog(_Lenient):
    """Stand-in for Gtk.Dialog whose run() returns a preset response."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.response: Any = None

    def get_content_area(self) -> MagicMock:
        """Return the content area."""
        return MagicMock()

    def add_button(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass

    def add_action_widget(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass

    def connect(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass

    def set_default_size(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass

    def show_all(self) -> None:
        """Accept the call and do nothing."""
        pass

    def destroy(self) -> None:
        """Accept the call and do nothing."""
        pass

    def run(self) -> Any:
        """Return the preset response, or OK when none is set."""
        if self.response is not None:
            return self.response
        from gi.repository import Gtk

        return Gtk.ResponseType.OK


# ------------------------------------------------------------
#
# _FakeLabel
#
# ------------------------------------------------------------
class _FakeLabel(_Lenient):
    """Stand-in for Gtk.Label that remembers its text and layout settings."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.selectable = False
        self.can_focus = True
        self.line_wrap = False
        self.text = ""
        self.markup = ""
        self.max_width_chars: int | None = None
        self.size_request: tuple[int, int] | None = None
        self.xalign = 0.5
        self.halign: Any = None

    def set_text(self, val: str) -> None:
        """Remember the text."""
        self.text = val

    def set_markup(self, val: str) -> None:
        """Remember the markup."""
        self.markup = val

    def set_use_markup(self, val: bool) -> None:
        """Accept the call and do nothing."""
        pass

    def set_selectable(self, val: bool) -> None:
        """Remember the selectable."""
        self.selectable = val

    def set_can_focus(self, val: bool) -> None:
        """Remember the can focus."""
        self.can_focus = val

    def set_line_wrap(self, val: bool) -> None:
        """Remember the line wrap."""
        self.line_wrap = val

    def set_line_wrap_mode(self, val: Any) -> None:
        """Accept the call and do nothing."""
        pass

    def set_halign(self, val: Any) -> None:
        """Remember the halign."""
        self.halign = val

    def set_xalign(self, val: float) -> None:
        """Remember the xalign."""
        self.xalign = val

    def set_max_width_chars(self, val: int) -> None:
        """Remember the max width chars."""
        self.max_width_chars = val

    def get_max_width_chars(self) -> int:
        """Return the max width chars."""
        return -1 if self.max_width_chars is None else self.max_width_chars

    def set_size_request(self, w: int, h: int) -> None:
        """Remember the size request."""
        self.size_request = (w, h)

    def get_size_request(self) -> tuple[int, int]:
        """Return the size request."""
        return self.size_request or (-1, -1)

    def set_hexpand(self, val: bool) -> None:
        """Remember the hexpand."""
        self.hexpand = val

    def set_vexpand(self, val: bool) -> None:
        """Remember the vexpand."""
        self.vexpand = val


# ------------------------------------------------------------
#
# _FakeGrid
#
# ------------------------------------------------------------
class _FakeGrid(_Lenient):
    """Stand-in for Gtk.Grid that remembers its spacing and expansion."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.col_spacing = 0
        self.row_spacing = 0
        self.hexpand = False
        self.vexpand = False

    def set_column_spacing(self, val: int) -> None:
        """Remember the column spacing."""
        self.col_spacing = val

    def set_row_spacing(self, val: int) -> None:
        """Remember the row spacing."""
        self.row_spacing = val

    def set_hexpand(self, val: bool) -> None:
        """Remember the hexpand."""
        self.hexpand = val

    def set_vexpand(self, val: bool) -> None:
        """Remember the vexpand."""
        self.vexpand = val

    def attach(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass


# ------------------------------------------------------------
#
# _FakeEntry
#
# ------------------------------------------------------------
class _FakeEntry(_Lenient):
    """Stand-in for Gtk.Entry that runs its "changed" callbacks."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self._text = ""
        self._callbacks: list[Any] = []

    def set_text(self, val: str) -> None:
        """Set the text and run the "changed" callbacks."""
        self._text = val
        for cb in self._callbacks:
            try:
                cb()
            except Exception:
                pass

    def get_text(self) -> str:
        """Return the text."""
        return self._text

    def set_width_chars(self, val: int) -> None:
        """Accept the call and do nothing."""
        pass

    def set_hexpand(self, val: bool) -> None:
        """Accept the call and do nothing."""
        pass

    def set_sensitive(self, val: bool) -> None:
        """Remember the sensitive."""
        self._sensitive = val

    def connect(self, signal: str, callback: Any, *args: Any) -> None:
        """Remember a "changed" callback; ignore other signals."""
        if signal == "changed":
            self._callbacks.append(callback)


# ------------------------------------------------------------
#
# _FakeRadioButton
#
# ------------------------------------------------------------
class _FakeRadioButton(_Lenient):
    """Stand-in for Gtk.RadioButton that keeps one button of a group active."""

    def __init__(self, group: Any = None, label: str = "") -> None:
        """Set up the stand-in with default values."""
        self._active = False
        self.group = group if group is not None else self
        self._peers = [self]
        if group is not None and hasattr(group, "_peers"):
            group._peers.append(self)
            self._peers = group._peers
        self.label = label
        self._callbacks: list[Any] = []

    @classmethod
    def new_with_label_from_widget(
        cls, group: Any = None, label: str = ""
    ) -> _FakeRadioButton:
        """Return a new button in the group; the first one starts active."""
        btn = cls(group, label)
        if group is None:
            btn._active = True
        return btn

    def set_active(self, val: bool) -> None:
        """Set the button's state, clearing its peers and running its callbacks."""
        self._active = val
        if val:
            for peer in self._peers:
                if peer is not self:
                    peer._active = False
        for cb in self._callbacks:
            try:
                cb(self)
            except Exception:
                pass

    def get_active(self) -> bool:
        """Return the active."""
        return self._active

    def connect(self, signal: str, callback: Any, *args: Any) -> None:
        """Remember a "toggled" callback; ignore other signals."""
        if signal == "toggled":
            self._callbacks.append(callback)


# ------------------------------------------------------------
#
# _FakeComboBoxText
#
# ------------------------------------------------------------
class _FakeComboBoxText(_Lenient):
    """Stand-in for Gtk.ComboBoxText with an entry child."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self._active = 0
        self._items: list[str] = []
        self._child = _FakeEntry()

    @classmethod
    def new_with_entry(cls) -> _FakeComboBoxText:
        """Return a new combo box with an entry."""
        return cls()

    def get_child(self) -> _FakeEntry:
        """Return the child."""
        return self._child

    def append_text(self, text: str) -> None:
        """Add an item to the list."""
        self._items.append(text)

    def set_active(self, val: int) -> None:
        """Remember the active."""
        self._active = val

    def get_active(self) -> int:
        """Return the active."""
        return self._active

    def set_hexpand(self, val: bool) -> None:
        """Accept the call and do nothing."""
        pass

    def connect(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass


# ------------------------------------------------------------
#
# _FakeButton
#
# ------------------------------------------------------------
class _FakeButton(_Lenient):
    """Stand-in for Gtk.Button that remembers its label and click callbacks."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self._label = kwargs.get("label", "")
        if args and isinstance(args[0], str):
            self._label = args[0]
        self._sensitive = True
        self._tooltip = ""
        self._clicked: list[tuple[Any, tuple[Any, ...]]] = []

    def set_label(self, val: str) -> None:
        """Remember the label."""
        self._label = val

    def get_label(self) -> str:
        """Return the label."""
        return self._label

    def set_sensitive(self, val: bool) -> None:
        """Remember the sensitive."""
        self._sensitive = val

    def get_sensitive(self) -> bool:
        """Return the sensitive."""
        return self._sensitive

    def set_hexpand(self, val: bool) -> None:
        """Accept the call and do nothing."""
        pass

    def set_tooltip_text(self, val: str) -> None:
        """Remember the tooltip text."""
        self._tooltip = val

    def get_tooltip_text(self) -> str:
        """Return the tooltip text."""
        return self._tooltip

    def connect(self, signal: str, callback: Any, *args: Any) -> None:
        """Remember a "clicked" callback with its extra arguments."""
        if signal == "clicked":
            self._clicked.append((callback, args))

    def clicked(self) -> None:
        """Run the "clicked" handlers, as pressing the button would."""
        for callback, args in self._clicked:
            callback(self, *args)

    def add(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass


# ------------------------------------------------------------
#
# _FakeWidget
#
# ------------------------------------------------------------
class _FakeWidget(_Lenient):
    """Any other widget (Box, Paned, Image, ...): every method is recorded.

    With the real Gtk loaded, a real container refuses a fake child, so every
    widget class the GWizard dialogs build is replaced, not only the ones the
    tests inspect.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.children: list[Any] = []

    def add(self, child: Any, *args: Any) -> None:
        """Remember a child widget."""
        self.children.append(child)

    def pack_start(self, child: Any, *args: Any) -> None:
        """Remember a child widget."""
        self.children.append(child)

    def pack_end(self, child: Any, *args: Any) -> None:
        """Remember a child widget."""
        self.children.append(child)


# ------------------------------------------------------------
#
# _FakeFileChooserDialog
#
# ------------------------------------------------------------
class _FakeFileChooserDialog(_FakeDialog):
    """File chooser: answers like a dialog and has no file selected."""

    def get_filename(self) -> str | None:
        """Return the filename."""
        return None


# ------------------------------------------------------------
#
# _FakeListStore
#
# ------------------------------------------------------------
class _FakeListStore(list):
    """A list of rows; ``append`` takes a row such as ``[label, value]``."""

    def __init__(self, *_column_types: Any) -> None:
        """Set up the stand-in with default values."""
        super().__init__()


# ------------------------------------------------------------
#
# _FakeComboBox
#
# ------------------------------------------------------------
class _FakeComboBox(_Lenient):
    """Stand-in for Gtk.ComboBox over a list model."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self._model: list[Any] = []
        self._active = 0

    @classmethod
    def new_with_model(cls, model: Any) -> _FakeComboBox:
        """Return a new combo box showing the rows of ``model``."""
        combo = cls()
        combo._model = list(model)
        return combo

    def set_active(self, val: int) -> None:
        """Remember the active."""
        self._active = val

    def get_active(self) -> int:
        """Return the active."""
        return self._active

    def get_active_iter(self) -> Any:
        """Return the active iter."""
        return self._active if 0 <= self._active < len(self._model) else None

    def get_model(self) -> Any:
        """Return the model."""
        return self._model

    def connect(self, *args: Any, **kwargs: Any) -> None:
        """Accept the call and do nothing."""
        pass


# ------------------------------------------------------------
#
# _FakeScrolledWindow
#
# ------------------------------------------------------------
class _FakeScrolledWindow(_Lenient):
    """Stand-in for Gtk.ScrolledWindow that remembers its children."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.children: list[Any] = []

    def add(self, child: Any) -> None:
        """Remember a child widget."""
        self.children.append(child)


# ------------------------------------------------------------
#
# _FakeCheckButton
#
# ------------------------------------------------------------
class _FakeCheckButton(_Lenient):
    """A check box: remembers whether it is ticked."""

    def __init__(self, *args: Any, label: str = "", **kwargs: Any) -> None:
        """Set up the stand-in with default values."""
        self.label = label
        self._active = False

    def set_active(self, val: bool) -> None:
        """Remember the active."""
        self._active = bool(val)

    def get_active(self) -> bool:
        """Return the active."""
        return self._active


_FAKES: dict[str, Any] = {
    "Dialog": _FakeDialog,
    "Label": _FakeLabel,
    "Grid": _FakeGrid,
    "Entry": _FakeEntry,
    "RadioButton": _FakeRadioButton,
    "CheckButton": _FakeCheckButton,
    "ComboBoxText": _FakeComboBoxText,
    "Button": _FakeButton,
    "ComboBox": _FakeComboBox,
    "ListStore": _FakeListStore,
    "ScrolledWindow": _FakeScrolledWindow,
    "Box": _FakeWidget,
    "CellRendererText": _FakeWidget,
    "FileChooserDialog": _FakeFileChooserDialog,
    "Image": _FakeWidget,
    # The media preview pane's image holder.
    "EventBox": _FakeWidget,
    "Paned": _FakeWidget,
    # Gramps' ProgressMeter (used by the media fix) builds a progress bar;
    # a real one needs a display and crashes a headless test run.
    "ProgressBar": _FakeWidget,
    "SizeGroup": _FakeWidget,
    "TextView": _FakeWidget,
    # Gramps' ProgressMeter drains events with "while events_pending()"; on a
    # mocked Gtk that would never end, so report that nothing is pending.
    "events_pending": lambda: False,
}
_originals: dict[str, Any] = {}


def gtk() -> Any:
    """
    Return the ``Gtk`` module, mocking PyGObject only when it is not installed.

    The real PyGObject is preferred, so tests that draw on real images (the
    media preview) work whichever test module is imported first.

    :returns: The (real or mock) ``Gtk`` module.
    """
    if "gi" not in sys.modules:
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
        except (ImportError, ValueError):
            gi_mock = MagicMock()
            sys.modules["gi"] = gi_mock
            sys.modules["gi.repository"] = gi_mock.repository
    from gi.repository import Gtk

    return Gtk


# Gramps message dialogs run a modal loop; with the real Gtk loaded that
# would wait for a click.  They are replaced by recording MagicMocks.
_MESSAGE_DIALOGS = (
    "ErrorDialog",
    "MessageHideDialog",
    "OkDialog",
    "QuestionDialog",
    "QuestionDialog2",
    "WarningDialog",
)
_dialog_originals: dict[str, Any] = {}


# SelectableLabel (and so Media Fix's TableLabel and HeaderLabel) lives in
# gramps.gui.gwizard.gwizard_filemerge_widgets.  The GWizard window tests in
# gramps/gui/gwizard/test import that module first, with the real Gtk, so its
# SelectableLabel subclasses the real Gtk.Label; a label built from it
# without a display crashes the test run.  install() swaps in a copy of the
# module loaded while the fakes are on Gtk, whose SelectableLabel subclasses
# the fake label.
_WIDGETS_MODULE = "gramps.gui.gwizard.gwizard_filemerge_widgets"
_fake_widgets: Any = None
_widget_originals: dict[str, Any] = {}


def _fake_widgets_module() -> Any:
    """
    Return a private copy of the GWizard widgets module built on the fakes.

    Call only while the fakes are on ``Gtk``.

    :returns: The copy, or None when the module cannot be found.
    """
    global _fake_widgets
    if _fake_widgets is None:
        spec = importlib.util.find_spec(_WIDGETS_MODULE)
        if spec is None or spec.loader is None:
            return None
        copy_spec = importlib.util.spec_from_file_location(
            _WIDGETS_MODULE + "_gtk_fakes", spec.origin
        )
        if copy_spec is None or copy_spec.loader is None:
            return None
        module = importlib.util.module_from_spec(copy_spec)
        copy_spec.loader.exec_module(module)
        _fake_widgets = module
    return _fake_widgets


def _install_widgets() -> None:
    """Point the widgets module's SelectableLabel at the fake-based copy."""
    try:
        real: Any = importlib.import_module(_WIDGETS_MODULE)
    except ImportError:
        return
    fake = _fake_widgets_module()
    if fake is None or real.SelectableLabel is fake.SelectableLabel:
        return
    _widget_originals.setdefault("SelectableLabel", real.SelectableLabel)
    real.SelectableLabel = fake.SelectableLabel


def _uninstall_widgets() -> None:
    """Restore the widgets module's real SelectableLabel."""
    real = sys.modules.get(_WIDGETS_MODULE)
    if real is not None:
        for name, original in _widget_originals.items():
            setattr(real, name, original)
    _widget_originals.clear()


def install() -> Any:
    """
    Put the fake widgets on ``Gtk`` (idempotent).

    Gramps' message dialogs are replaced too, so a test that does not patch
    one of them cannot block on a modal window when the real Gtk is loaded.

    :returns: The ``Gtk`` module.
    """
    module = gtk()
    for name, fake in _FAKES.items():
        current = getattr(module, name, None)
        if current is not fake:
            _originals.setdefault(name, current)
            setattr(module, name, fake)
    _install_widgets()
    from gramps.gui import dialog

    for name in _MESSAGE_DIALOGS:
        if name not in _dialog_originals and hasattr(dialog, name):
            _dialog_originals[name] = getattr(dialog, name)
            setattr(dialog, name, MagicMock(name=name))
    return module


def uninstall() -> None:
    """Restore the Gtk attributes and Gramps dialogs that :func:`install` replaced."""
    module = gtk()
    for name, original in _originals.items():
        setattr(module, name, original)
    _originals.clear()
    _uninstall_widgets()
    from gramps.gui import dialog

    for name, original in _dialog_originals.items():
        setattr(dialog, name, original)
    _dialog_originals.clear()
