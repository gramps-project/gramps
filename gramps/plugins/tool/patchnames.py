#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2006  Donald N. Allingham
# Copyright (C) 2008       Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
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

"""Tools/Database Processing/Extract Information from Names"""

# -------------------------------------------------------------------------
#
# python modules
#
# -------------------------------------------------------------------------
import re
from collections.abc import Iterator
from copy import deepcopy
from typing import Any

# -------------------------------------------------------------------------
#
# gnome/gtk
#
# -------------------------------------------------------------------------
from gi.repository import Gtk

# -------------------------------------------------------------------------
#
# gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import URL_MANUAL_PAGE
from gramps.gui.plug import tool
from gramps.gen.lib import NameOriginType, Surname
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Tools" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Extract_Information_from_Names", "manual")

# -------------------------------------------------------------------------
#
# constants
#
# -------------------------------------------------------------------------

# List of possible surname prefixes. Notice that you must run the tool
# multiple times for prefixes such as "van der".
PREFIX_LIST = [
    "de",
    "van",
    "von",
    "di",
    "le",
    "du",
    "dela",
    "della",
    "des",
    "vande",
    "ten",
    "da",
    "af",
    "den",
    "das",
    "dello",
    "del",
    "en",
    "ein",
    "el" "et",
    "les",
    "lo",
    "los",
    "un",
    "um",
    "una",
    "uno",
    "der",
    "ter",
    "te",
    "die",
]

CONNECTOR_LIST = [
    "e",
    "y",
]
CONNECTOR_LIST_NONSPLIT = ["de", "van"]

_title_re = re.compile(r"^ ([A-Za-z][A-Za-z]+\.) \s+ (.+) $", re.VERBOSE)
_nick_re = re.compile(r"(.+) \s* [(\"] (.+) [)\"]", re.VERBOSE)


# -------------------------------------------------------------------------
#
# Search each name in the database, and compare the firstname against the
# form of "Name (Nickname)".  If it matches, change the first name entry
# to "Name" and add "Nickname" into the nickname field.  Also, search for
# surname prefixes. If found, change the name entry and put the prefix in
# the name prefix field.
#
# -------------------------------------------------------------------------


from gramps.plugins.tool.namereview import NameBatchReview


class PatchNames(NameBatchReview):
    """Retain complete primary-Name extraction and explicit original actions."""

    titleid = 1
    nickid = 2
    pref1id = 3
    compid = 4
    help_page = WIKI_HELP_PAGE
    help_section = WIKI_HELP_SEC

    def __init__(
        self,
        dbstate: Any,
        user: Any,
        options_class: Any,
        name: str,
        callback: Any = None,
    ) -> None:
        """Keep all original extraction settings editable until a complete read."""
        super().__init__(
            dbstate,
            user,
            options_class,
            name,
            callback,
            _("Name and title extraction tool"),
            "interface.patchnames",
            680,
            400,
        )
        if self.fail:
            return
        self.prefixbox = Gtk.Entry()
        self.conbox = Gtk.Entry()
        self.connsbox = Gtk.Entry()
        for caption, entry, defaults in (
            (_("Prefixes to search for:"), self.prefixbox, PREFIX_LIST),
            (_("Connectors splitting surnames:"), self.conbox, CONNECTOR_LIST),
            (
                _("Connectors not splitting surnames:"),
                self.connsbox,
                CONNECTOR_LIST_NONSPLIT,
            ),
        ):
            row = Gtk.Box(spacing=6)
            label = Gtk.Label(label=caption, xalign=0)
            row.pack_start(label, False, False, 0)
            entry.set_text(", ".join(defaults))
            entry.get_accessible().set_name(caption)
            row.pack_start(entry, True, True, 0)
            self.settings_box.pack_start(row, False, False, 0)
            self.observe(entry, ("changed",), self.cb_settings_changed)
        self.description.set_text(
            _(
                "Only primary Names are analysed. Mark each original nickname, title, "
                "given-name prefix or compound-surname action. The selected row shows "
                "their combined native result; compound replacement can supersede a "
                "selected surname-prefix edit. Regex fragments retain their native "
                "meaning. Correct a rejected expression and read again. Cancel closes "
                "without accepting changes. Repeat the tool to extract further layers."
            )
        )
        self.show()
        self.start_read()

    def settings(self) -> tuple[str, str, str]:
        """Capture exact editable prefix and connector expressions."""
        return (
            self.prefixbox.get_text(),
            self.conbox.get_text(),
            self.connsbox.get_text(),
        )

    def prepare(self, run: dict[str, Any]) -> Iterator[None]:
        """Analyse primary Names in original Person order without live mutation."""
        self.prefix_list, self.connector_list, self.connector_list_nonsplit = (
            [value.strip() for value in text.split(",")] for text in run["settings"]
        )
        self._fn_prefix_re = re.compile(
            r"(\S+)\s+(%s)\s*$" % "|".join(self.prefix_list), re.IGNORECASE
        )
        self._sn_prefix_re = re.compile(
            r"^\s*(%s)\s+(.+)" % "|".join(self.prefix_list), re.IGNORECASE
        )
        self._sn_con_re = re.compile(
            r"^\s*(.+)\s+(%s)\s+(.+)" % "|".join(self.connector_list), re.IGNORECASE
        )
        run["actions"] = {}
        reader = iter(self.db.iter_people())
        try:
            for person in reader:
                handle = person.get_handle()
                run["inventory"].append((handle, self.signature(person)))
                primary = person.get_primary_name()
                actions = self.analyse_name(primary)
                if actions:
                    run["records"][handle] = deepcopy(person)
                    run["actions"][handle] = actions
                    for action in (
                        self.nickid,
                        self.titleid,
                        self.pref1id,
                        self.compid,
                    ):
                        if action in actions:
                            proposed = self.transform(
                                deepcopy(primary), actions, {action}
                            )
                            caption = {
                                self.nickid: _("Nickname"),
                                self.titleid: _("Title", "Person"),
                                self.pref1id: _("Prefix in given name"),
                                self.compid: _("Compound surname"),
                            }[action]
                            before_value, after_value = self.action_values(
                                primary, proposed, action
                            )
                            run["rows"].append(
                                {
                                    "key": (handle, action),
                                    "handle": handle,
                                    "id": person.get_gramps_id(),
                                    "name": primary.get_name(),
                                    "type": caption,
                                    "before": before_value,
                                    "after": after_value,
                                }
                            )
                            yield None
                yield None
        finally:
            close = getattr(reader, "close", None)
            if close is not None:
                close()

    def analyse_name(self, name: Any) -> dict[int, Any]:
        """Retain original extraction precedence and all surname components."""
        actions: dict[int, tuple[Any, ...]] = {}
        first = name.get_first_name()

        old_prefix = []
        old_surn = []
        old_con = []
        old_prim = []
        old_orig = []
        for surn in name.get_surname_list():
            old_prefix.append(surn.get_prefix())
            old_surn.append(surn.get_surname())
            old_con.append(surn.get_connector())
            old_prim.append(surn.get_primary())
            old_orig.append(surn.get_origintype())

        if name.get_title():
            old_title = [name.get_title()]
        else:
            old_title = []
        new_title = []

        match = _title_re.match(first)
        while match:
            groups = match.groups()
            first = groups[1]
            new_title.append(groups[0])
            match = _title_re.match(first)
        matchnick = _nick_re.match(first)

        if new_title:
            titleval = (" ".join(old_title + new_title), first)
            actions[self.titleid] = titleval
        elif matchnick:
            # we check for nick, which changes given name like title
            groups = matchnick.groups()
            nickval = (groups[0], groups[1])
            actions[self.nickid] = nickval
        else:
            # Try to find the name prefix in the given name, also this
            # changes given name
            match = self._fn_prefix_re.match(first)
            if match and old_prefix:
                groups = match.groups()
                if old_prefix[0]:
                    # Put the found prefix before the old prefix
                    new_prefix = " ".join([groups[1], old_prefix[0]])
                else:
                    new_prefix = groups[1]
                pref1val = (groups[0], new_prefix, groups[1])
                actions[self.pref1id] = pref1val

        # check for Gedcom import of compound surnames
        if len(old_surn) == 1 and old_con[0] == "":
            prefixes = old_prefix[0].split(",")
            surnames = old_surn[0].split(",")
            if len(prefixes) > 1 and len(prefixes) == len(surnames):
                # assume a list of prefix and a list of surnames
                prefixes = [value.strip() for value in prefixes]
                surnames = [value.strip() for value in surnames]
                primaries = [False] * len(prefixes)
                primaries[0] = True
                origs = []
                for ind in range(len(prefixes)):
                    origs.append(NameOriginType())
                origs[0] = old_orig[0]
                compoundval = (
                    surnames,
                    prefixes,
                    [""] * len(prefixes),
                    primaries,
                    origs,
                )
                actions[self.compid] = compoundval
                # GEDCOM reconstruction remains separate from compound analysis.
                return actions

        # Next, try to split surname in compounds: prefix surname connector
        found = False
        new_prefix_list = []
        new_surname_list = []
        new_connector_list = []
        new_prim_list = []
        new_orig_list = []
        for pref, surn, con, prim, orig in zip(
            old_prefix, old_surn, old_con, old_prim, old_orig
        ):
            cont = True
            surnval = surn.split()
            if surnval == []:
                new_prefix_list.append(pref)
                new_surname_list.append("")
                new_connector_list.append(con)
                new_prim_list.append(prim)
                new_orig_list.append(orig)
                cont = False
                continue
            val = surnval.pop(0)
            while cont:
                new_prefix_list.append(pref)
                new_surname_list.append("")
                new_connector_list.append(con)
                new_prim_list.append(prim)
                new_orig_list.append(orig)

                while cont and (val.lower() in self.prefix_list):
                    found = True
                    if new_prefix_list[-1]:
                        new_prefix_list[-1] += " " + val
                    else:
                        new_prefix_list[-1] = val
                    try:
                        val = surnval.pop(0)
                    except IndexError:
                        val = ""
                        cont = False
                # after prefix we have a surname
                if cont:
                    new_surname_list[-1] = val
                    try:
                        val = surnval.pop(0)
                    except IndexError:
                        val = ""
                        cont = False
                # if value after surname indicates continue, then continue
                while cont and (val.lower() in self.connector_list_nonsplit):
                    # add this val to the current surname
                    new_surname_list[-1] += " " + val
                    try:
                        val = surnval.pop(0)
                    except IndexError:
                        val = ""
                        cont = False
                # if previous is non-splitting connector, then add new val
                # to current surname
                if cont and (
                    new_surname_list[-1].split()[-1].lower()
                    in self.connector_list_nonsplit
                ):
                    new_surname_list[-1] += " " + val
                    try:
                        val = surnval.pop(0)
                    except IndexError:
                        val = ""
                        cont = False
                # if next is a connector, add it to the surname
                if cont and val.lower() in self.connector_list:
                    found = True
                    if new_connector_list[-1]:
                        new_connector_list[-1] = " " + val
                    else:
                        new_connector_list[-1] = val
                    try:
                        val = surnval.pop(0)
                    except IndexError:
                        val = ""
                        cont = False
                # initialize for a next surname in case there are still
                # val
                if cont:
                    found = True  # we split surname
                    pref = ""
                    con = ""
                    prim = False
                    orig = NameOriginType()
        if found:
            compoundval = (
                new_surname_list,
                new_prefix_list,
                new_connector_list,
                new_prim_list,
                new_orig_list,
            )
            actions[self.compid] = compoundval

        return actions

    @staticmethod
    def action_values(before: Any, after: Any, action: int) -> tuple[str, str]:
        """Retain literal extracted values, including every compound component."""
        if action == PatchNames.nickid:
            return before.get_nick_name(), after.get_nick_name()
        if action == PatchNames.titleid:
            return before.get_title(), after.get_title()
        if action == PatchNames.pref1id:
            return (
                before.get_surname_list()[0].get_prefix(),
                after.get_surname_list()[0].get_prefix(),
            )
        values = []
        for name in (before, after):
            values.append(
                "-".join(
                    "[%s,%s%s]"
                    % (
                        surname.get_prefix(),
                        surname.get_surname(),
                        (
                            "," + surname.get_connector()
                            if surname.get_connector()
                            else ""
                        ),
                    )
                    for surname in name.get_surname_list()
                )
            )
        return values[0], values[1]

    def transform(self, name: Any, actions: dict[int, Any], selected: set[int]) -> Any:
        """Apply original nickname/title/prefix/compound ordering to a copy."""
        if self.nickid in selected:
            given, nickname = actions[self.nickid]
            name.set_first_name(given.strip())
            name.set_nick_name(nickname.strip())
        if self.titleid in selected:
            title, given = actions[self.titleid]
            name.set_first_name(given.strip())
            name.set_title(title.strip())
        if self.pref1id in selected:
            given, _total, prefix = actions[self.pref1id]
            name.set_first_name(given.strip())
            first_surname = name.get_surname_list()[0]
            old_prefix = first_surname.get_prefix().strip()
            first_surname.set_prefix(
                prefix
                if old_prefix in ("", prefix.strip())
                else "%s %s" % (prefix, old_prefix)
            )
        if self.compid in selected:
            surnames, prefixes, connectors, primaries, origins = actions[self.compid]
            replacement = []
            for surname, prefix, connector, primary, origin in zip(
                surnames, prefixes, connectors, primaries, origins
            ):
                component = Surname()
                component.set_surname(surname.strip())
                component.set_prefix(prefix.strip())
                component.set_connector(connector.strip())
                component.set_primary(primary)
                component.set_origintype(origin)
                replacement.append(component)
            name.set_surname_list(replacement)
        return name

    def proposed(self, run: dict[str, Any], handle: Any, marks: dict[Any, bool]) -> Any:
        """Retain every original candidate Person commit, including unmarked ones."""
        person = deepcopy(run["records"][handle])
        actions = run["actions"][handle]
        selected = {action for action in actions if marks.get((handle, action), True)}
        self.transform(person.get_primary_name(), actions, selected)
        return person

    def inspect(self, run: dict[str, Any], row: dict[str, Any]) -> str:
        """Show all original primary-Name fields and the actual combined result."""
        handle = row["handle"]
        before = run["records"][handle].get_primary_name()
        after = self.proposed(run, handle, self._marks).get_primary_name()
        return _(
            "Exact Person handle: %(handle)s\nPerson ID: %(id)s\nPrimary Name only; alternate Names remain unchanged.\n\nBefore:\n%(before)s\n\nCombined selected result:\n%(after)s\n\nNative order is nickname, title, given-name prefix, then compound replacement. Compound replacement can supersede a selected surname-prefix action. Every original candidate retains its Person commit even if all actions are unmarked."
        ) % {
            "handle": handle,
            "id": row["id"],
            "before": self.name_text(before),
            "after": self.name_text(after),
        }


# -------------------------------------------------------------------------
# PatchNamesOptions
# -------------------------------------------------------------------------
class PatchNamesOptions(tool.ToolOptions):
    """Retain original registration options and saved-tool handling."""

    def __init__(self, name: str, person_id: Any = None) -> None:
        """Initialise the native extraction tool options."""
        tool.ToolOptions.__init__(self, name, person_id)
