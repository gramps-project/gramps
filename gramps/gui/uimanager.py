#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2018      Paul Culley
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
A replacement UIManager and ActionGroup.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Sequence
import copy
from typing import Final, TypeAlias
import logging
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gio, Gtk

from ..gen.const import GRAMPS_LOCALE as glocale
from ..gen.config import config
from ..gen.utils.file import parse_data_fragment

LOG = logging.getLogger("gui.uimanager")


ACTION_NAME: Final = 0  # tuple index for action name
ACTION_CB: Final = 1  # tuple index for action callback
ACTION_ACC: Final = 2  # tuple index for action accelerator
ACTION_ST: Final = 3  # tuple index for action state


ActionHandler: TypeAlias = Callable[..., object] | None
ActionSpec: TypeAlias = (
    tuple[str, ActionHandler]
    | tuple[str, ActionHandler, str | None]
    | tuple[str, ActionHandler, str | None, bool | str | None]
)


class ActionGroup:
    """This class represents a group of actions that can be manipulated
    together.
    """

    def __init__(
        self, name: str, actionlist: list[ActionSpec] | None = None, prefix: str = "win"
    ) -> None:
        """
        @param name: the action group name, used to match to the 'groups'
                     attribute in the ui xml.
        @type name: string
        @type actionlist: list
        @param actionlist: the list of actions to add
            The list contains tuples with the following contents:
            string: Action Name
            method: signal callback function.
                    None if just adding an accelerator
            string: accelerator ex: '<Primary>Enter' or '' for no accelerator.
                    optional for non-stateful actions.
            state: initial state for stateful actions.
                'True' or 'False': the action is interpreted as a checkbox.
                'None': non stateful action (optional)
                'string': the action is interpreted as a Radio button
        @type prefix: str
        @param prefix: the prefix used by this group.  If not provided, 'win'
                       is assumed.
        """
        self.name = name
        self.actionlist = actionlist if actionlist else []
        self.prefix = prefix + "."
        self.act_group: Gio.ActionMap | None = None
        self.sensitive = True

    def add_actions(self, actionlist: Sequence[ActionSpec]) -> None:
        """Add a list of actions to the current list
        @type actionlist: list
        @param actionlist: the list of actions to add
        """
        self.actionlist.extend(actionlist)


class UIManager:
    """
    This is Gramps UIManager, it is designed to replace the deprecated Gtk
    UIManager.  The replacement is not exact, but performs similar
    functions, in some case with the same method names and parameters.
    It is designed to be a singleton.  The menu portion of this is responsible
    only for Gramps main window menus and toolbar.
    This was implemented to extend Gtk.Builder functions to allow editing
    (merging) of the original builder XML with additional XML fragments during
    operations.  This allows changing of the menus and toolbar when the tree is
    loaded, views are changed etc.

    The ActionGroup portions can also be used by other windows.  Other windows
    needing menus or toolbars can create them via Gtk.Builder.
    """

    def __init__(self, app: Gtk.Application, initial_xml: str | bytes) -> None:
        """
        @param app: Gramps Gtk.Application reference
        @type app: Gtk.Application
        @param initial_xml: Initial (primary) XML string for Gramps menus and
            toolbar
        @type changexml: string

        The xml is basically Gtk Builder xml, in particular the various menu
        and toolbar elements.  It is possible to add other elements as well.
        The xml this supports has been extended in two ways;
        1) there is an added "groups=" attribute to elements.  This
           attribute associates the element with one or more named ActionGroups
           for making the element visible or not.  If 'groups' is missing, the
           element will be shown as long as enclosing elements are shown.  The
           element will be shown if the group is present and considered visible
           by the uimanager.  If more than one group is needed, they should be
           separated by a space.
        2) there is an added <placeholder> tag supported; this is used to mark
           a place where merged UI XML can be inserted.  During the update_menu
           processing, elements enclosed in this tag pair are promoted to the
           level of the placeholder tag, and the placeholder tag is removed.

        Note that any elements can be merged (replaced) by the
        add_ui_from_string method, not just placeholders.  This works by
        matching the "id=" attribute on the element, and replacing the
        original element with the one from the add method.

        Note that when added elements are removed by the remove_ui method, they
        are replaced by the containing xml (with the 'id=') only, so don't put
        anything inside of the containing xml to start with as it will be lost
        during editing.
        """
        self.app = app  # the Gtk.Application of Gramps
        self.et_xml = parse_data_fragment(initial_xml)
        self.builder: Gtk.Builder | None = None
        self.toolbar: Gtk.Toolbar | None = None
        self.action_groups: list[ActionGroup] = []
        self.show_groups: list[str] = []
        self.accel_dict: dict[str, str] = {}

    def _visible_xml(self) -> str:
        """Flatten visible placeholders on a copy, retaining all source commands."""
        visible = frozenset(self.show_groups)

        def filter_children(parent: ET.Element) -> None:
            """Apply visibility before traversing a hidden branch."""
            children: list[ET.Element] = []
            for child in parent:
                groups = child.attrib.pop("groups", "").split()
                if groups and visible.isdisjoint(groups):
                    continue
                if len(child):
                    filter_children(child)
                if child.tag == "placeholder":
                    children.extend(child)
                elif (
                    child.tag == "section"
                    and not len(child)
                    and child.get("id") != "menubar-update"
                ):
                    continue
                elif child.tag == "submenu" and all(
                    part.tag == "attribute" for part in child
                ):
                    continue
                else:
                    children.append(child)
            parent[:] = children

        editable = copy.deepcopy(self.et_xml)
        filter_children(editable)
        return ET.tostring(editable).decode("ascii")

    @staticmethod
    def _toolbar_controls(toolbar: Gtk.Toolbar) -> dict[str, Gtk.Widget]:
        """Name icon-only commands and index their keyboard targets for focus recovery."""
        from .workspace import menu_text

        controls: dict[str, Gtk.Widget] = {}
        for item in toolbar.get_children():
            if isinstance(item, Gtk.SeparatorToolItem):
                continue
            child = item.get_child()
            control = child if isinstance(child, Gtk.Button) else item
            tooltip = item.get_tooltip_text() or control.get_tooltip_text()
            label = item.get_label() if isinstance(item, Gtk.ToolButton) else None
            if label and item.get_use_underline():
                label = menu_text(label)
            name = label or tooltip
            if name:
                for widget in (item, control):
                    accessible = widget.get_accessible()
                    if not accessible.get_name():
                        accessible.set_name(name)
                    if tooltip and tooltip != name and not accessible.get_description():
                        accessible.set_description(tooltip)
            action = (
                item.get_action_name() if isinstance(item, Gtk.Actionable) else None
            )
            identity = action or Gtk.Buildable.get_name(item) or name
            if identity:
                controls[identity] = control
        return controls

    def update_menu(self, init: bool = False) -> None:
        """Build the replacement menu and toolbar before detaching live controls."""
        replacement = Gtk.Builder()
        replacement.set_translation_domain(glocale.get_localedomain())
        replacement.add_from_string(self._visible_xml())
        toolbar = replacement.get_object("ToolBar")
        controls = self._toolbar_controls(toolbar) if toolbar is not None else {}
        if init:
            self.app.menubar = replacement.get_object("menubar")
            self.app.set_menubar(self.app.menubar)
        else:
            previous = self.toolbar
            section = replacement.get_object("menubar-update")
            if section is None or (previous is not None and toolbar is None):
                raise ValueError("Incomplete desktop menu definition")
            if previous is not None:
                parent = previous.get_parent()
                if parent is None:
                    raise ValueError("The desktop toolbar is not attached")
                shown = previous.get_visible()
                focused = next(
                    (
                        key
                        for key, widget in self._toolbar_controls(previous).items()
                        if widget.is_focus()
                    ),
                    None,
                )
                style = config.get("interface.toolbar-style")
                toolbar.set_style(
                    {0: Gtk.ToolbarStyle.BOTH, 1: Gtk.ToolbarStyle.TEXT}.get(
                        style, Gtk.ToolbarStyle.ICONS
                    )
                )
                parent.pack_start(toolbar, False, True, 0)
                parent.remove(previous)
                if shown:
                    toolbar.show_all()
                    if focused in controls:
                        controls[focused].grab_focus()
                else:
                    toolbar.hide()
            self.app.menubar.remove_all()
            self.app.menubar.append_section(None, section)
        self.toolbar = toolbar
        self.builder = replacement

    def _apply_fragments(self, changes: Sequence[str], remove: bool) -> None:
        """Parse an entire change set first and match identifiers literally."""
        updates: list[tuple[str, ET.Element]] = []
        for fragment in changes:
            if not fragment:
                continue
            element = parse_data_fragment(fragment)
            identifier = element.get("id")
            if not identifier:
                raise ValueError("A menu fragment must specify an id")
            updates.append((identifier, element))
        for identifier, element in updates:
            match = next(
                (
                    (parent, index)
                    for parent in self.et_xml.iter()
                    for index, child in enumerate(parent)
                    if child.get("id") == identifier
                ),
                None,
            )
            if match is None:
                if not remove:
                    self.et_xml.append(element)
            else:
                parent, index = match
                if remove:
                    del parent[index][:]
                else:
                    parent[index] = element

    def add_ui_from_string(self, changexml: Sequence[str]) -> Sequence[str]:
        """Merge named view and plug-in fragments and return their removal handle."""
        self._apply_fragments(changexml, remove=False)
        return changexml

    def remove_ui(self, change_xml: Sequence[str]) -> None:
        """Clear the matching containers without losing the insertion points."""
        self._apply_fragments(change_xml, remove=True)

    def get_widget(self, obj: str) -> Gtk.Widget | None:
        """Get the object from the builder.
        @param obj: the widget to get
        @type obj: string
        @return: the object
        """
        return self.builder.get_object(obj) if self.builder is not None else None

    def insert_action_group(
        self, group: ActionGroup, gio_group: Gio.SimpleActionGroup | None = None
    ) -> None:
        """
        This inserts (actually overwrites any matching actions) the action
        group's actions to the app.
        By default (with no gio_group), the action group is added to the main
        Gramps window and the group assumes a 'win' prefix.
        If not using the main window, the window MUST have the 'application'
        property set for the accels to work.  In this case the actiongroups
        must be created like the following:

            # create Gramps ActionGroup
            self.action_group = ActionGroup('name', actions, 'prefix')
            # create Gio action group
            act_grp = SimpleActionGroup()
            # associate window with Gio group and its prefix
            window.insert_action_group('prefix', act_grp)
            # make the window 'application' aware
            window.set_application(uimanager.app)
            # tell the uimanager about the groups.
            uimanager.insert_action_group(self.action_group, act_grp)

        @param group: the action group
        @type group: ActionGroup
        @param gio_group: the Gio action group associated with a window.
        @type gio_group: Gio.SimpleActionGroup
        """
        if gio_group:
            window_group = group.act_group = gio_group
        elif group.act_group:
            window_group = group.act_group
        else:
            window_group = group.act_group = self.app.window
        for item in group.actionlist:
            if not Gio.action_name_is_valid(item[ACTION_NAME]):
                LOG.warning("**Invalid action name %s", item[ACTION_NAME])
            # deal with accelerator overrides from a file
            accel = self.accel_dict.get(group.prefix + item[ACTION_NAME])
            if accel:
                self.app.set_accels_for_action(
                    group.prefix + item[ACTION_NAME], [accel]
                )
            elif len(item) > 2 and item[ACTION_ACC]:
                # deal with accelerators defined in the group
                accels = self.app.get_actions_for_accel(item[ACTION_ACC])
                if accels:
                    # diagnostic printout; a duplicate accelerator may be
                    # a problem if both are valid for the same window at
                    # the same time.  If the actions are for a different
                    # window, this is not an error.  Here we assume a
                    # different prefix is used for different windows.
                    for accel in accels:
                        if group.prefix in accel:
                            LOG.warning("**Duplicate Accelerator %s", item[ACTION_ACC])
                self.app.set_accels_for_action(
                    group.prefix + item[ACTION_NAME], [item[ACTION_ACC]]
                )
            if len(item) <= 3 or item[ACTION_ST] is None:
                # Normal stateless actions
                action = Gio.SimpleAction.new(item[ACTION_NAME], None)
                if item[ACTION_CB]:  # in case we have only accelerator
                    action.connect("activate", item[ACTION_CB])
            elif isinstance(item[ACTION_ST], str):
                # Radio Actions
                action = Gio.SimpleAction.new_stateful(
                    item[ACTION_NAME],
                    GLib.VariantType.new("s"),
                    GLib.Variant("s", item[ACTION_ST]),
                )
                action.connect("change-state", item[ACTION_CB])
            elif isinstance(item[ACTION_ST], bool):
                # Checkbox actions
                action = Gio.SimpleAction.new_stateful(
                    item[ACTION_NAME],
                    None,
                    GLib.Variant.new_boolean(item[ACTION_ST]),
                )
                action.connect("change-state", item[ACTION_CB])
            else:
                raise ValueError("Invalid action state")
            window_group.add_action(action)
        self.action_groups.append(group)
        # if action sensitivity was set prior to actually inserting into
        # UIManager, we need to do it now that we have the action
        if not group.sensitive:
            self.set_actions_sensitive(group, False)

    def remove_action_group(self, group: ActionGroup) -> None:
        """This removes the ActionGroup from the UIManager

        @param group: the action group
        @type group: ActionGroup
        """
        if group.act_group:
            window_group = group.act_group
        else:
            window_group = self.app.window
        for item in group.actionlist:
            window_group.remove_action(item[ACTION_NAME])
            self.app.set_accels_for_action(group.prefix + item[ACTION_NAME], [])
        self.action_groups.remove(group)

    def get_action_groups(self) -> list[ActionGroup]:
        """This returns a list of action Groups installed into the UIManager.
        @return: list of groups
        """
        return self.action_groups

    def set_actions_sensitive(self, group: ActionGroup, value: bool) -> None:
        """This sets an ActionGroup enabled or disabled.  A disabled action
        will be greyed out in the UI.

        @param group: the action group
        @type group: ActionGroup
        @param value: the state of the group
        @type value: bool
        """
        if group.act_group:
            for item in group.actionlist:
                action = group.act_group.lookup_action(item[ACTION_NAME])
                if action:
                    # We check in case the group has not been inserted into
                    # UIManager yet
                    action.set_enabled(value)
        group.sensitive = value

    def get_actions_sensitive(self, group: ActionGroup) -> bool:
        """This gets an ActionGroup sensitive setting.  A disabled action
        will be greyed out in the UI.
        We assume that the first action represents the group.

        @param group: the action group
        @type group: ActionGroup
        @return: the state of the group
        """
        if group.actionlist:
            action = self.get_action(group, group.actionlist[0][ACTION_NAME])
            if action is not None:
                return bool(action.get_enabled())
        return group.sensitive

    def set_actions_visible(self, group: ActionGroup, value: bool) -> None:
        """This sets an ActionGroup visible and enabled or invisible and
        disabled.  Make sure that the menuitems or sections and toolbar items
        have the 'groups=' xml attribute matching the group name for this to
        work correctly.

        @param group: the action group
        @type group: ActionGroup
        @param value: the state of the group
        @type value: bool
        """
        self.set_actions_sensitive(group, value)
        if value:
            if group.name not in self.show_groups:
                self.show_groups.append(group.name)
        else:
            if group.name in self.show_groups:
                self.show_groups.remove(group.name)

    def get_action(self, group: ActionGroup, actionname: str) -> Gio.Action | None:
        """Return a single action from the group.
        @param group: the action group
        @type group: ActionGroup
        @param actionname: the action name
        @type actionname: string
        @return: Gio.Action
        """
        if group.act_group is None:
            return None
        return group.act_group.lookup_action(actionname)

    def enable_all_actions(self, state: bool) -> None:
        """Temporarily suspend actions while retaining group sensitivity."""
        for group in self.action_groups:
            if group.act_group:
                for item in group.actionlist:
                    action = group.act_group.lookup_action(item[ACTION_NAME])
                    if action:
                        # We check in case the group has not been inserted into
                        # UIManager yet
                        action.set_enabled(group.sensitive if state else False)

    def dump_all_accels(self) -> None:
        """A function used diagnostically to see what accels are present.
        This will only dump the current accel set, if other non-open windows
        or views have accels, you will need to open them and run this again
        and manually merge the result files.  The results are in a
        'gramps.accel' file located in the current working directory."""
        out_dict = {}
        for group in self.action_groups:
            for item in group.actionlist:
                act = group.prefix + item[ACTION_NAME]
                accels = self.app.get_accels_for_action(
                    group.prefix + item[ACTION_NAME]
                )
                out_dict[act] = accels[0] if accels else ""
        import json

        with open(
            "gramps.accel",
            "w",
        ) as hndl:
            accels = json.dumps(out_dict, indent=0).replace('\n"', '\n# "')
            hndl.write(accels)

    def load_accels(self, filename: str) -> None:
        """This function loads accels from a file such as created by
        dump_all_accels.  The file contents is basically a Python dict
        definition.  As such it contains a line for each dict element.
        These elements can be commented out with '#' at the beginning of the
        line.

        If used, this file overrides the accels defined in other Gramps code.
        As such it must be loaded before any insert_action_group calls.
        """
        try:
            with open(filename, encoding="utf-8-sig") as handle:
                content = handle.read(1024 * 1024 + 1)
            if len(content) > 1024 * 1024:
                raise ValueError
            overrides = ast.literal_eval(content)
            if not isinstance(overrides, dict) or not all(
                isinstance(key, str)
                and isinstance(value, str)
                and (not value or Gtk.accelerator_parse(value)[0])
                for key, value in overrides.items()
            ):
                raise ValueError
        except (OSError, ValueError, SyntaxError, TypeError, RecursionError):
            LOG.warning("Ignoring unreadable keyboard shortcut settings")
            return
        self.accel_dict = overrides


INVALID_CHARS = [" ", "_", "(", ")", ",", "'"]


def valid_action_name(text: str) -> str:
    """This function cleans up action names to avoid some illegal
    characters.  It does NOT clean up non-ASCII characters.
    This is used for plugin IDs to clean them up.  It would be better if we
    made all plugin ids:
    ASCII Alphanumeric and the '.' or '-' characters."""
    for char in INVALID_CHARS:
        text = text.replace(char, "-")
    return text
