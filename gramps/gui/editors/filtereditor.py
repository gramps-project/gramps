#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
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
Custom Filter Editor tool.
"""

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------

# ------------------------------------------------------------------------
#
# Set up logging
#
# ------------------------------------------------------------------------
import logging
from copy import deepcopy
from time import monotonic
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gramps.gen.dbstate import DbState
    from gramps.gui.displaystate import DisplayState

log = logging.getLogger(".filtereditor")

# -------------------------------------------------------------------------
#
# GTK/GNOME
#
# -------------------------------------------------------------------------
from gi.repository import Gtk
from gi.repository import Gdk
from gi.repository import GObject
from gi.repository import GLib

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.sgettext
from gramps.gen.filters import GenericFilterFactory, FilterList, reload_custom_filters
from ..listmodel import ListModel
from ..managedwindow import ManagedWindow
from ..dialog import QuestionDialog, ErrorDialog
from gramps.gen.const import RULE_GLADE, URL_MANUAL_PAGE
from ..display import display_help
from gramps.gen.errors import WindowActiveError, FilterError
from gramps.gen.lib import (
    AttributeType,
    DNAAttributeType,
    DNAProviderType,
    DNATestType,
    EventType,
    FamilyRelType,
    NameOriginType,
    NameType,
    NoteType,
    PlaceType,
)
from gramps.gen.filters import rules
from ..autocomp import StandardCustomSelector, fill_entry
from ..selectors import SelectorFactory
from gramps.gen.display.name import displayer as _nd
from gramps.gen.display.place import displayer as _pd
from gramps.gen.utils.db import family_name
from gramps.gen.utils.string import conf_strings
from ..widgets import DateEntry
from gramps.gen.datehandler import displayer
from gramps.gen.config import config
from gramps.gui.widgets.persistenttreeview import PersistentTreeView
from gramps.gen.types import AnyHandle
from gramps.gui.utils import edit_object

# -------------------------------------------------------------------------
#
# Constants
#
# -------------------------------------------------------------------------
WIKI_HELP_PAGE = "%s_-_Filters" % URL_MANUAL_PAGE
WIKI_HELP_SEC = _("Add_Rule_dialog", "manual")
WIKI_HELP_SEC2 = _("Define_Filter_dialog", "manual")
WIKI_HELP_SEC3 = _("Custom_Filters", "manual")


def save_draft_copy(owner: ManagedWindow, library: FilterList) -> None:
    """Keep accepted definitions in an explicitly chosen separate XML library."""
    chooser = Gtk.FileChooserDialog(
        title=_("Save filter draft copy"),
        transient_for=owner.window,
        action=Gtk.FileChooserAction.SAVE,
    )
    chooser.add_buttons(
        _("Cancel"), Gtk.ResponseType.CANCEL, _("Save copy"), Gtk.ResponseType.OK
    )
    chooser.set_do_overwrite_confirmation(True)
    chooser.set_current_name("custom-filter-drafts.xml")
    try:
        if chooser.run() == Gtk.ResponseType.OK:
            library.save_copy(chooser.get_filename())
    except Exception as error:
        ErrorDialog(_("Draft copy could not be saved"), str(error), parent=owner.window)
    finally:
        chooser.destroy()


def publish_library(library: FilterList, uistate: Any, namespace: str) -> None:
    """Announce persisted definitions and accepted renames to native consumers."""
    reload_custom_filters()
    renames = list(library.pending_renames)
    library.pending_renames.clear()
    for space, old_name, new_name in renames:
        uistate.emit("filter-name-changed", (space, old_name, new_name))
    spaces = set(library.filter_namespaces) | {namespace}
    for space in spaces:
        uistate.emit("filters-changed", (space,))


def definition_signature(filt: Any) -> tuple[Any, ...]:
    """Compare persisted definition fields without runtime preparation caches."""
    return (
        filt.get_name(),
        filt.get_comment(),
        filt.get_logical_op(),
        filt.get_invert(),
        [
            (type(rule), deepcopy(list(rule.values())), rule.use_regex, rule.use_case)
            for rule in filt.get_rules()
        ],
    )


# dictionary mapping FILTER_TYPE of views to Filter window name
_TITLES = {
    "Person": _("Person Filters"),
    "Family": _("Family Filters"),
    "Event": _("Event Filters"),
    "Place": _("Place Filters"),
    "Source": _("Source Filters"),
    "Media": _("Media Filters"),
    "Repository": _("Repository Filters"),
    "Note": _("Note Filters"),
    "Citation": _("Citation Filters"),
    "DNATest": _("DNA Test Filters"),
    "DNAMatch": _("DNA Match Filters"),
}

_name2typeclass = {
    _("Personal event:"): EventType,
    _("Family event:"): EventType,
    _("Event type:"): EventType,
    _("Personal attribute:"): AttributeType,
    _("Family attribute:"): AttributeType,
    _("Event attribute:"): AttributeType,
    _("Media attribute:"): AttributeType,
    _("Relationship type:"): FamilyRelType,
    _("Note type:"): NoteType,
    _("Name type:"): NameType,
    _("Surname origin type:"): NameOriginType,
    _("Place type:"): PlaceType,
    _("DNA test attribute:"): DNAAttributeType,
    _("DNA match attribute:"): DNAAttributeType,
    _("Provider:"): DNAProviderType,
    _("Matching service:"): DNAProviderType,
    _("Test type:"): DNATestType,
}


# -------------------------------------------------------------------------
#
# MyBoolean - check button with standard interface
#
# -------------------------------------------------------------------------
class MyBoolean(Gtk.CheckButton):
    def __init__(self, label=None):
        Gtk.CheckButton.__init__(self)
        self.set_label(label)
        self.show()

    def get_text(self):
        """
        Return the text to save.

        It should be the same no matter the present locale (English or numeric
        types).
        This class sets this to get_display_text, but when localization
        is an issue (events/attr/etc types) then it has to be overridden.

        """
        return str(int(self.get_active()))

    def set_text(self, val):
        """
        Set the selector state to display the passed value.
        """
        is_active = bool(int(val))
        self.set_active(is_active)


# -------------------------------------------------------------------------
#
# MyInteger - spin button with standard interface
#
# -------------------------------------------------------------------------
class MyInteger(Gtk.SpinButton):
    def __init__(self, min, max):
        Gtk.SpinButton.__init__(self)
        self.set_adjustment(
            Gtk.Adjustment(value=min, lower=min, upper=max, step_increment=1)
        )
        self.show()

    def get_text(self):
        return str(self.get_value_as_int())

    def set_text(self, val):
        self.set_value(int(val))


# -------------------------------------------------------------------------
#
# MyFilters - Combo box with list of filters with a standard interface
#
# -------------------------------------------------------------------------
class MyFilters(Gtk.ComboBox):
    """
    Class to present a combobox of selectable filters.
    """

    def __init__(self, filters, filter_name=None):
        """
        Construct the combobox from the entries of the filters list.

        Filter_name is name of calling filter.
        If filter_name is given, it will be excluded from the dropdown box.

        """
        Gtk.ComboBox.__init__(self)
        store = Gtk.ListStore(GObject.TYPE_STRING)
        self.set_model(store)
        cell = Gtk.CellRendererText()
        self.pack_start(cell, True)
        self.add_attribute(cell, "text", 0)
        # remove own name from the list if given.
        self.flist = sorted(
            f.get_name()
            for f in filters
            if filter_name is None or f.get_name() != filter_name
        )

        for fname in self.flist:
            store.append(row=[fname])
        self.set_active(0)
        self.show()

    def get_text(self):
        active = self.get_active()
        if active < 0:
            return ""
        return self.flist[active]

    def set_text(self, val):
        if val in self.flist:
            self.set_active(self.flist.index(val))


# -------------------------------------------------------------------------
#
# MyList - Combo box to allow entries
#
# -------------------------------------------------------------------------
class MyList(Gtk.ComboBox):
    def __init__(self, clist, clist_trans, default=0):
        Gtk.ComboBox.__init__(self)
        store = Gtk.ListStore(GObject.TYPE_STRING)
        self.set_model(store)
        cell = Gtk.CellRendererText()
        self.pack_start(cell, True)
        self.add_attribute(cell, "text", 0)
        self.clist = clist
        for name in clist_trans:
            store.append(row=[name])
        self.set_active(default)
        self.show()

    def get_text(self):
        active = self.get_active()
        return self.clist[active]

    def set_text(self, val):
        if val in self.clist:
            self.set_active(self.clist.index(val))


# -------------------------------------------------------------------------
#
# MyLesserEqualGreater - Combo box to allow selection of "<", "=", or ">"
#
# -------------------------------------------------------------------------
class MyLesserEqualGreater(Gtk.ComboBox):
    def __init__(self, default=0):
        Gtk.ComboBox.__init__(self)
        store = Gtk.ListStore(GObject.TYPE_STRING)
        self.set_model(store)
        cell = Gtk.CellRendererText()
        self.pack_start(cell, True)
        self.add_attribute(cell, "text", 0)
        self.clist = ["less than", "equal to", "greater than"]
        self.clist_trans = [_("less than"), _("equal to"), _("greater than")]
        for name in self.clist_trans:
            store.append(row=[name])
        self.set_active(default)
        self.show()

    def get_text(self):
        active = self.get_active()
        if active < 0:
            return "equal to"
        return self.clist[active]

    def set_text(self, val):
        if val in self.clist:
            self.set_active(self.clist.index(val))
        else:
            self.set_active(self.clist.index("equal to"))


# -------------------------------------------------------------------------
#
# MyPlaces - AutoCombo text entry with list of places attached. Provides
#            a standard interface
#
# -------------------------------------------------------------------------
class MyPlaces(Gtk.Entry):
    def __init__(self, places):
        Gtk.Entry.__init__(self)

        fill_entry(self, places)
        self.show()


# -------------------------------------------------------------------------
#
# MyID - Person/GRAMPS ID selection box with a standard interface
#
# -------------------------------------------------------------------------
class MyID(Gtk.Box):
    _invalid_id_txt = _("Not a valid ID")
    _empty_id_txt = _invalid_id_txt

    obj_name = {
        "Person": _("Person"),
        "Family": _("Family"),
        "Event": _("Event"),
        "Place": _("Place"),
        "Source": _("Source"),
        "Media": _("Media"),
        "Repository": _("Repository"),
        "Note": _("Note"),
        "Citation": _("Citation"),
        "DNATest": _("DNA Test"),
        "DNAMatch": _("DNA Match"),
    }

    def __init__(self, dbstate, uistate, track, namespace="Person"):
        Gtk.Box.__init__(self)
        self.set_orientation(Gtk.Orientation.HORIZONTAL)
        self.set_homogeneous(False)
        self.set_spacing(6)
        self.dbstate = dbstate
        self.db = dbstate.db
        self.uistate = uistate
        self.track = track

        self.namespace = namespace
        self.entry = Gtk.Entry()
        self.entry.show()
        self.button = Gtk.Button()
        self.button.set_label(_("Select..."))
        self.button.connect("clicked", self.button_press)
        self.button.show()
        self.pack_start(self.entry, True, True, 0)
        self.add(self.button)
        self.button.set_tooltip_text(
            _("Select %s from a list") % self.obj_name[namespace]
        )
        self.show()
        self.set_text("")

    def button_press(self, obj):
        obj_class = self.namespace
        selector = SelectorFactory(obj_class)
        inst = selector(self.dbstate, self.uistate, self.track)
        val = inst.run()
        if val is None:
            self.set_text("")
        else:
            self.set_text(val.get_gramps_id())

    def get_text(self):
        return str(self.entry.get_text())

    def name_from_gramps_id(self, gramps_id):
        if self.namespace == "Person":
            person = self.db.get_person_from_gramps_id(gramps_id)
            name = _nd.display_name(person.get_primary_name())
        elif self.namespace == "Family":
            family = self.db.get_family_from_gramps_id(gramps_id)
            name = family_name(family, self.db)
        elif self.namespace == "Event":
            event = self.db.get_event_from_gramps_id(gramps_id)
            name = str(event.get_type)
        elif self.namespace == "Place":
            place = self.db.get_place_from_gramps_id(gramps_id)
            name = _pd.display(self.db, place)
        elif self.namespace == "Source":
            source = self.db.get_source_from_gramps_id(gramps_id)
            name = source.get_title()
        elif self.namespace == "Citation":
            citation = self.db.get_citation_from_gramps_id(gramps_id)
            name = citation.get_page()
        elif self.namespace == "Media":
            obj = self.db.get_media_from_gramps_id(gramps_id)
            name = obj.get_path()
        elif self.namespace == "Repository":
            repo = self.db.get_repository_from_gramps_id(gramps_id)
            name = repo.get_name()
        elif self.namespace == "Note":
            note = self.db.get_note_from_gramps_id(gramps_id)
            name = note.get()
        elif self.namespace == "DNATest":
            dnatest = self.db.get_dnatest_from_gramps_id(gramps_id)
            name = dnatest.account_name
        elif self.namespace == "DNAMatch":
            dnamatch = self.db.get_dnamatch_from_gramps_id(gramps_id)
            name = dnamatch.gramps_id
        return name

    def set_text(self, val):
        if not val:
            self.entry.set_tooltip_text(self._empty_id_txt)
        else:
            try:
                name = self.name_from_gramps_id(val)
                self.entry.set_tooltip_text(name)
            except AttributeError:
                self.entry.set_tooltip_text(self._invalid_id_txt)
        self.entry.set_text(val)


# -------------------------------------------------------------------------
#
# MySource - select ID of sources with a standard interface
#
# -------------------------------------------------------------------------
class MySource(MyID):
    _empty_id_txt = _(
        "Give or select a source ID, leave empty to find objects" " with no source."
    )

    def __init__(self, dbstate, uistate, track):
        MyID.__init__(self, dbstate, uistate, track, namespace="Source")
        self.entry.set_tooltip_text(self._empty_id_txt)


# -------------------------------------------------------------------------
#
# MyPerson - select ID of people with a standard interface
#
# -------------------------------------------------------------------------
class MyPerson(MyID):
    _empty_id_txt = _("Give or select a person ID.")

    def __init__(self, dbstate, uistate, track):
        MyID.__init__(self, dbstate, uistate, track, namespace="Person")
        self.entry.set_tooltip_text(self._empty_id_txt)


# -------------------------------------------------------------------------
#
# MyDNAMatch - select ID of DNA matches with a standard interface
#
# -------------------------------------------------------------------------
class MyDNAMatch(MyID):
    _empty_id_txt = _("Give or select a DNA match ID.")

    def __init__(self, dbstate, uistate, track):
        MyID.__init__(self, dbstate, uistate, track, namespace="DNAMatch")
        self.entry.set_tooltip_text(self._empty_id_txt)


# -------------------------------------------------------------------------
#
# MySelect
#
# -------------------------------------------------------------------------
class MySelect(Gtk.ComboBox):
    def __init__(self, type_class, additional):
        # we need to inherit and have an combobox with an entry
        Gtk.ComboBox.__init__(self, has_entry=True)
        self.type_class = type_class
        self.sel = StandardCustomSelector(
            type_class._I2SMAP,
            self,
            type_class._CUSTOM,
            type_class._DEFAULT,
            additional,
            type_class._MENU,
        )
        self.show()

    def get_text(self):
        return self.type_class(self.sel.get_values()).xml_str()

    def set_text(self, val):
        tc = self.type_class()
        tc.set_from_xml_str(val)
        self.sel.set_values((int(tc), str(tc)))


# -------------------------------------------------------------------------
#
# MyEntry
#
# -------------------------------------------------------------------------
class MyEntry(Gtk.Entry):
    def __init__(self):
        Gtk.Entry.__init__(self)
        self.show()


# -------------------------------------------------------------------------
#
# EditRule
#
# -------------------------------------------------------------------------
class EditRule(ManagedWindow):
    def __init__(
        self,
        namespace,
        dbstate,
        uistate,
        track,
        filterdb,
        val,
        label,
        update,
        filter_name,
    ):
        ManagedWindow.__init__(self, uistate, track, EditRule)
        self.namespace = namespace
        self.dbstate = dbstate
        self.db = dbstate.db
        self.filterdb = filterdb
        self.update_rule = update
        self.filter_name = filter_name

        self.active_rule = val
        self.define_glade("rule_editor", RULE_GLADE)

        self.set_window(
            self.get_widget("rule_editor"), self.get_widget("rule_editor_title"), label
        )
        self.setup_configs("interface.edit-rule", 600, 450)
        self.window.hide()
        self.valuebox = self.get_widget("valuebox")
        self.rname_filter = self.get_widget("ruletreefilter")
        self.rule_name = self.get_widget("rulename")
        self.description = self.get_widget("description")

        objectlist = self.get_widget("ruletree")
        self.rname = PersistentTreeView(uistate, "filt_edit")
        scrolledwindow = self.get_widget("box2")
        scrolledwindow.remove(objectlist)
        scrolledwindow.add(self.rname)

        self.notebook = Gtk.Notebook()
        self.notebook.set_show_tabs(0)
        self.notebook.set_show_border(0)
        self.notebook.show()
        self.valuebox.pack_start(self.notebook, True, True, 0)
        self.page_num = 0
        self.page = []
        self.class2page = {}

        if self.namespace == "Person":
            class_list = rules.person.editor_rule_list
        elif self.namespace == "Family":
            class_list = rules.family.editor_rule_list
        elif self.namespace == "Event":
            class_list = rules.event.editor_rule_list
        elif self.namespace == "Source":
            class_list = rules.source.editor_rule_list
        elif self.namespace == "Citation":
            class_list = rules.citation.editor_rule_list
        elif self.namespace == "Place":
            class_list = rules.place.editor_rule_list
        elif self.namespace == "Media":
            class_list = rules.media.editor_rule_list
        elif self.namespace == "Repository":
            class_list = rules.repository.editor_rule_list
        elif self.namespace == "Note":
            class_list = rules.note.editor_rule_list
        elif self.namespace == "DNATest":
            class_list = rules.dnatest.editor_rule_list
        elif self.namespace == "DNAMatch":
            class_list = rules.dnamatch.editor_rule_list
        else:
            class_list = []

        for class_obj in class_list:
            arglist = class_obj.labels
            vallist = []
            tlist = []
            pos = 0
            l2 = Gtk.Label(label=class_obj.name, halign=Gtk.Align.START)
            l2.show()
            grid = Gtk.Grid()
            grid.set_border_width(12)
            grid.set_column_spacing(6)
            grid.set_row_spacing(6)
            grid.show()
            for v in arglist:
                if isinstance(v, tuple):
                    # allows filter to create its own GUI element
                    l = Gtk.Label(label=v[0], halign=Gtk.Align.END)
                else:
                    l = Gtk.Label(label=v, halign=Gtk.Align.END)
                l.show()
                if v == _("Place:"):
                    t = MyPlaces([])
                elif v in [_("Reference count:"), _("Number of instances:")]:
                    t = MyInteger(0, 999)
                elif v == _("Reference count must be:"):
                    t = MyLesserEqualGreater()
                elif v == _("Number must be:"):
                    t = MyLesserEqualGreater(2)
                elif v == _("Number of generations:"):
                    t = MyInteger(1, 32)
                elif v == _("ID:"):
                    t = MyID(self.dbstate, self.uistate, self.track, self.namespace)
                elif v == _("Person ID:"):
                    t = MyPerson(self.dbstate, self.uistate, self.track)
                elif v == _("Source ID:"):
                    t = MySource(self.dbstate, self.uistate, self.track)
                elif v == _("DNA match ID:"):
                    t = MyDNAMatch(self.dbstate, self.uistate, self.track)
                elif v == _("Filter name:"):
                    t = MyFilters(
                        self.filterdb.get_filters(self.namespace), self.filter_name
                    )
                # filters of another namespace, name may be same as caller!
                elif v == _("Person filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Person"))
                elif v == _("Family filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Family"))
                elif v == _("Event filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Event"))
                elif v == _("Source filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Source"))
                elif v == _("Repository filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Repository"))
                elif v == _("Place filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Place"))
                elif v == _("Citation filter name:"):
                    t = MyFilters(self.filterdb.get_filters("Citation"))
                elif v == _("DNA test filter name:"):
                    t = MyFilters(self.filterdb.get_filters("DNATest"))
                elif v in _name2typeclass:
                    additional = None
                    if v in (
                        _("Event type:"),
                        _("Personal event:"),
                        _("Family event:"),
                    ):
                        additional = self.db.get_event_types()
                    elif v == _("Personal attribute:"):
                        additional = self.db.get_person_attribute_types()
                    elif v == _("Family attribute:"):
                        additional = self.db.get_family_attribute_types()
                    elif v == _("Event attribute:"):
                        additional = self.db.get_event_attribute_types()
                    elif v == _("Media attribute:"):
                        additional = self.db.get_media_attribute_types()
                    elif v == _("DNA test attribute:"):
                        additional = self.db.get_dnatest_attribute_types()
                    elif v == _("DNA match attribute:"):
                        additional = self.db.get_dnamatch_attribute_types()
                    elif v == _("Relationship type:"):
                        additional = self.db.get_family_relation_types()
                    elif v == _("Note type:"):
                        additional = self.db.get_note_types()
                    elif v == _("Name type:"):
                        additional = self.db.get_name_types()
                    elif v == _("Surname origin type:"):
                        additional = self.db.get_origin_types()
                    elif v == _("Place type:"):
                        additional = sorted(
                            self.db.get_place_types(), key=lambda s: s.lower()
                        )
                    t = MySelect(_name2typeclass[v], additional)
                elif v == _("Inclusive:"):
                    t = MyBoolean(_("Include selected Record ID"))
                elif v == _("Case sensitive:"):
                    t = MyBoolean(_("Use exact case of letters"))
                elif v == _("Regular-Expression matching:"):
                    t = MyBoolean(_("Use regular expression"))
                elif v == _("Include Family events:"):
                    t = MyBoolean(_("Also family events where person is spouse"))
                elif v == _("Primary Role:"):
                    t = MyBoolean(_("Only include primary participants"))
                elif v == _("Tag:"):
                    taglist = [""]
                    taglist = taglist + [
                        tag.get_name() for tag in dbstate.db.iter_tags()
                    ]
                    t = MyList(taglist, taglist)
                elif v == _("Confidence level:"):
                    t = MyList(
                        list(map(str, list(range(5)))),
                        [_(conf_strings[i]) for i in range(5)],
                    )
                elif v == _("Chromosome:"):
                    chromosomes = [str(i) for i in range(1, 23)] + ["X", "Y", "MT"]
                    t = MyList(
                        [""] + chromosomes,
                        [_("Any")] + chromosomes,
                    )
                elif v == _("Origin:"):
                    t = MyList(
                        ["", "0", "1", "2", "3"],
                        [
                            _("Any"),
                            _("Unassigned"),
                            _("Unknown"),
                            _("Maternal"),
                            _("Paternal"),
                        ],
                    )
                elif v == _("IBD state:"):
                    t = MyList(
                        ["", "0", "1", "2"],
                        [_("Any"), _("Unknown"), _("HIR"), _("FIR")],
                    )
                elif v == _("Ancestor confidence:"):
                    t = MyList(
                        ["", "0", "1", "2", "3"],
                        [
                            _("Any"),
                            _("Possible"),
                            _("Probable"),
                            _("Confirmed"),
                            _("Rejected"),
                        ],
                    )
                elif v == _("Date:"):
                    t = DateEntry(self.uistate, self.track)
                elif v == _("Day of Week:"):
                    long_days = displayer.long_days
                    days_of_week = long_days[2:] + long_days[1:2]
                    t = MyList(list(map(str, range(7))), days_of_week)
                elif v == _("Units:"):
                    t = MyList([0, 1, 2], [_("kilometers"), _("miles"), _("degrees")])
                elif isinstance(v, tuple):
                    # allow filter to create its own GUI element
                    t = v[1](self.db)
                else:
                    t = MyEntry()
                t.set_hexpand(True)
                tlist.append(t)
                grid.attach(l, 0, pos, 1, 1)
                grid.attach(t, 1, pos, 1, 1)
                pos += 1

            use_regex = None
            use_case = None
            if class_obj.allow_regex:
                use_regex = Gtk.CheckButton(label=_("Use regular expressions"))
                tip = _(
                    "Interpret the contents of string fields as regular "
                    "expressions:\n"
                    ".\tA decimal point will match any character.\n"
                    "?\tA question mark will match zero or one occurences "
                    "of the previous character or group.\n"
                    "*\tAn asterisk will match zero or more occurences.\n"
                    "+\tA plus sign will match one or more occurences.\n"
                    "()\tUse parentheses to group expressions.\n"
                    "|\tSpecify alternatives using a vertical bar.\n"
                    "^\tA caret will match the start of a line.\n"
                    "$\tA dollar sign will match the end of a line."
                )
                use_regex.set_tooltip_text(tip)
                grid.attach(use_regex, 1, pos, 1, 1)

                pos += 1
                use_case = Gtk.CheckButton(label=_("Case sensitive"))
                grid.attach(use_case, 1, pos, 1, 1)
                use_regex.connect("toggled", self.regex_selection, use_case)
                use_case.set_sensitive(False)

            self.page.append((class_obj, vallist, tlist, use_regex, use_case))

            # put the grid into a scrollable area:
            scrolled_win = Gtk.ScrolledWindow()
            scrolled_win.add(grid)
            scrolled_win.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scrolled_win.show()
            self.notebook.append_page(scrolled_win, Gtk.Label(label=class_obj.name))
            self.class2page[class_obj] = self.page_num
            self.page_num = self.page_num + 1
        self.page_num = 0
        self.store = Gtk.TreeStore(GObject.TYPE_STRING, GObject.TYPE_PYOBJECT)
        self.ruletree_filter = self.store.filter_new()
        self.ruletree_filter.set_visible_func(self.rtree_visible_func)
        self.selection = self.rname.get_selection()
        col = Gtk.TreeViewColumn(_("Rule Name"), Gtk.CellRendererText(), text=0)
        self.rname.append_column(col)
        self.rname.set_model(self.ruletree_filter)

        prev = None
        last_top = None

        top_level = {}
        top_node = {}

        #
        # If editing a rule, get the name so that we can select it later
        #
        sel_node = None
        if self.active_rule is not None:
            self.sel_class = self.active_rule.__class__
        else:
            self.sel_class = None

        keys = sorted(class_list, key=lambda x: x.name, reverse=True)
        catlist = sorted(set(class_obj.category for class_obj in keys))

        for category in catlist:
            top_node[category] = self.store.insert_after(None, last_top)
            top_level[category] = []
            last_top = top_node[category]
            self.store.set(last_top, 0, category, 1, "")

        for class_obj in keys:
            category = class_obj.category
            top_level[category].append(class_obj.name)
            node = self.store.insert_after(top_node[category], prev)
            self.store.set(node, 0, class_obj.name, 1, class_obj)

            # if this is an edit rule, save the node
            if class_obj == self.sel_class:
                sel_node = (top_node[category], node)

        if sel_node:
            self.select_iter(sel_node)
            page = self.class2page[self.active_rule.__class__]
            self.notebook.set_current_page(page)
            self.display_values(self.active_rule.__class__)
            class_obj, vallist, tlist, use_regex, use_case = self.page[page]
            r = list(self.active_rule.values())
            for i in range(0, min(len(tlist), len(r))):
                tlist[i].set_text(r[i])
            if class_obj.allow_regex:
                use_regex.set_active(self.active_rule.use_regex)
                use_case.set_active(self.active_rule.use_case)
                self.regex_selection()

        self.selection.connect("changed", self.on_node_selected)
        self.rname.connect("button-press-event", self._button_press)
        self.rname.connect("key-press-event", self._key_press)
        self.get_widget("rule_editor_ok").connect("clicked", self.rule_ok)
        self.get_widget("rule_editor_cancel").connect("clicked", self.close_window)
        self.get_widget("rule_editor_help").connect("clicked", self.on_help_clicked)
        self.rname_filter.connect("changed", self.on_rname_filter_changed)

        self._set_size()
        config.register("interface.edit-rule-pane", 205)
        panepos = config.get("interface.edit-rule-pane")
        self.get_widget("hpaned1").set_position(panepos)
        self.rname.restore_column_size()
        self.show()

    def regex_selection(self, widget=None, use_case=None):
        if use_case:
            if widget and widget.get_active():
                use_case.set_sensitive(True)
            else:
                use_case.set_active(False)
                use_case.set_sensitive(False)

    def select_iter(self, data: tuple[Gtk.TreeIter, Gtk.TreeIter]) -> None:
        """Expand and select a stored rule through the visible filter model."""
        _top_node, child = data
        path = self.ruletree_filter.convert_child_path_to_path(
            self.store.get_path(child)
        )
        if path is not None:
            self.rname.expand_to_path(path)
            self.selection.select_path(path)

    def _button_press(self, obj, event):
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            return self.expand_collapse()

    def _key_press(self, obj, event):
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return self.expand_collapse()
        return False

    def expand_collapse(self):
        """
        Expand or collapse the selected parent name node.
        Return True if change done, False otherwise
        """
        store, paths = self.selection.get_selected_rows()
        if paths and len(paths[0].get_indices()) == 1:
            if self.rname.row_expanded(paths[0]):
                self.rname.collapse_row(paths[0])
            else:
                self.rname.expand_row(paths[0], 0)
            return True
        return False

    def on_help_clicked(self, obj):
        """
        Display the relevant portion of Gramps manual.
        """
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC)

    def close_window(self, obj):
        panepos = self.get_widget("hpaned1").get_position()
        config.set("interface.edit-rule-pane", panepos)
        self.close()

    def on_node_selected(self, obj):
        """
        Update the informational display on the right hand side of the dialog
        box with the description of the selected report.
        """
        store, node = self.selection.get_selected()
        if node:
            class_obj = store.get_value(node, 1)
            self.display_values(class_obj)

    def on_rname_filter_changed(self, obj):
        """
        Update the ruletree based on the filter.
        """
        self.ruletree_filter.refilter()

    def display_values(self, class_obj):
        if class_obj in self.class2page:
            page = self.class2page[class_obj]
            self.notebook.set_current_page(page)
            self.valuebox.set_sensitive(1)
            self.rule_name.set_text(class_obj.name)
            self.description.set_text(class_obj.description)
        else:
            self.valuebox.set_sensitive(0)
            self.rule_name.set_text(_("No rule selected"))
            self.description.set_text("")

    def rule_ok(self, obj):
        if self.rule_name.get_text() == _("No rule selected"):
            return

        try:
            page = self.notebook.get_current_page()
            class_obj, vallist, tlist, use_regex, use_case = self.page[page]
            value_list = [str(sclass.get_text()) for sclass in tlist]
            if class_obj.allow_regex:
                new_rule = class_obj(
                    value_list, use_regex.get_active(), use_case.get_active()
                )
            else:
                new_rule = class_obj(value_list)

            self.update_rule(self.active_rule, new_rule)
            self.close()
        except KeyError:
            pass

    def rtree_visible_func(self, model, iter, data):
        """
        Callback function to determine if a row of the tree is visible
        """
        filter_text = self.rname_filter.get_text()
        tree_text = model[iter][0]
        children = model[iter].iterchildren()
        result = (
            not tree_text or children.iter or filter_text.lower() in tree_text.lower()
        )
        return result


# -------------------------------------------------------------------------
#
# EditFilter
#
# -------------------------------------------------------------------------
class EditFilter(ManagedWindow):
    def __init__(
        self,
        namespace,
        dbstate,
        uistate,
        track,
        gfilter,
        filterdb,
        update=None,
        selection_callback=None,
    ):
        ManagedWindow.__init__(self, uistate, track, self)
        self.namespace = namespace
        self.update = update
        self.dbstate = dbstate
        self.db = dbstate.db
        self.original = gfilter
        self.original_name = gfilter.get_name()
        self._original_signature = definition_signature(gfilter)
        self._was_existing = gfilter in filterdb.filter_namespaces.get(namespace, [])
        self.filter = FilterList.detached_filter(namespace, gfilter)
        self.filterdb = filterdb
        self.selection_callback = selection_callback

        self.define_glade("define_filter", RULE_GLADE, also_load=["model1"])

        self.set_window(
            self.get_widget("define_filter"),
            self.get_widget("definition_title"),
            _("Define filter"),
        )
        self.setup_configs("interface.edit-filter", 500, 420)

        objectlist = self.get_widget("rule_list")
        self.rule_list = PersistentTreeView(uistate, "filt_rule")
        self.rule_list.set_vexpand(True)
        scrolledwindow = self.get_widget("scrolledwindow1")
        scrolledwindow.remove(objectlist)
        scrolledwindow.add(self.rule_list)

        self.rlist = ListModel(
            self.rule_list,
            [(_("Name"), -1, 150), (_("Values"), -1, 150)],
            self.select_row,
            self.on_edit_clicked,
        )

        self.fname = self.get_widget("filter_name")
        self.logical = self.get_widget("rule_apply")
        self.logical_not = self.get_widget("logical_not")
        self.comment = self.get_widget("comment")
        self.ok_btn = self.get_widget("definition_ok")
        self.edit_btn = self.get_widget("definition_edit")
        self.del_btn = self.get_widget("definition_delete")
        self.add_btn = self.get_widget("definition_add")
        self.move_up = Gtk.Button(label=_("Move rule up"))
        self.move_down = Gtk.Button(label=_("Move rule down"))
        self.move_up.connect("clicked", self.cb_move_up)
        self.move_down.connect("clicked", self.cb_move_down)
        for button in (self.move_up, self.move_down):
            self.add_btn.get_parent().pack_start(button, False, False, 0)

        self.ok_btn.connect("clicked", self.on_ok_clicked)
        self.edit_btn.connect("clicked", self.on_edit_clicked)
        self.del_btn.connect("clicked", self.on_delete_clicked)
        self.add_btn.connect("clicked", self.on_add_clicked)

        self.get_widget("definition_help").connect("clicked", self.on_help_clicked)
        self.get_widget("definition_cancel").connect("clicked", self.close_window)
        self.fname.connect("changed", self.filter_name_changed)
        draft_copy = Gtk.Button(label=_("Save draft copy…"))
        draft_copy.connect("clicked", self.cb_save_draft_copy)
        self.window.get_action_area().pack_start(draft_copy, False, False, 0)

        op = self.filter.get_logical_op()
        # WARNING: must be listed in this order:
        if op == "sequence":
            self.logical.get_model().append(
                [_("Legacy sequential operator — choose a supported operator")]
            )
        self.logical.set_active(["and", "or", "one", "sequence"].index(op))
        self.logical.connect("changed", self.filter_name_changed)
        self.logical_not.set_active(self.filter.get_invert())
        if self.filter.get_name():
            self.fname.set_text(self.filter.get_name())
        self.comment.set_text(self.filter.get_comment())
        self.draw_rules()
        self.filter_name_changed(self.fname)

        self._set_size()
        self.rule_list.restore_column_size()
        self.show()

    def on_help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC2)

    def close_window(self, obj):
        self.close()

    def filter_name_changed(self, obj):
        name = str(self.fname.get_text()).strip()
        # Make sure that the name is not empty
        # and not in the list of existing filters (excluding this one)
        names = [
            filt.get_name().strip()
            for filt in self.filterdb.get_filters(self.namespace)
            if filt is not self.original
            or self.original
            not in self.filterdb.filter_namespaces.get(self.namespace, [])
        ]
        self.ok_btn.set_sensitive(
            bool(name)
            and name not in names
            and self.logical.get_active() in (0, 1, 2)
            and self.filterdb.load_error is None
        )

    def select_row(self, obj):
        store, node = self.rlist.get_selected()
        if node:
            self.edit_btn.set_sensitive(True)
            self.del_btn.set_sensitive(True)
            index = self.filter.get_rules().index(self.rlist.get_object(node))
            self.move_up.set_sensitive(index > 0)
            self.move_down.set_sensitive(index + 1 < len(self.filter.get_rules()))
        else:
            self.edit_btn.set_sensitive(False)
            self.del_btn.set_sensitive(False)
            self.move_up.set_sensitive(False)
            self.move_down.set_sensitive(False)

    def draw_rules(self, selected: Any = None) -> None:
        """Render the detached rule order and retain an exact selected rule."""
        self.rlist.clear()
        for r in self.filter.get_rules():
            self.rlist.add([r.name, r.display_values()], r, select=r is selected)

    def on_ok_clicked(self, obj):
        self.filter_name_changed(self.fname)
        if not self.ok_btn.get_sensitive():
            return
        if definition_signature(self.original) != self._original_signature or (
            self._was_existing
            and self.original
            not in self.filterdb.filter_namespaces.get(self.namespace, [])
        ):
            ErrorDialog(
                _("The original definition changed"),
                _(
                    "Another accepted edit or dependency rename changed this definition while its draft was open. Save a draft copy to keep your current work, then reopen the current definition before replacing it."
                ),
                parent=self.window,
            )
            return
        n = str(self.fname.get_text()).strip()
        self.filter.set_name(n)
        self.filter.set_comment(str(self.comment.get_text()).strip())
        val = self.logical.get_active()
        op = ["and", "or", "one"][val]
        self.filter.set_logical_op(op)
        self.filter.set_invert(self.logical_not.get_active())
        filters = self.filterdb.filter_namespaces.setdefault(self.namespace, [])
        if self.original in filters:
            filters.remove(self.original)
        previous_name = self.original.get_name()
        self.filterdb.add(self.namespace, self.filter)
        self.filterdb.rename_references(self.namespace, previous_name, n)
        self.original = self.filter
        self._original_signature = definition_signature(self.original)
        self._was_existing = True
        try:
            self.filterdb.save()
        except Exception as error:
            ErrorDialog(
                _("Filter changes have not been saved"),
                _(
                    "Your accepted definition and dependency changes remain in this window. The existing library has been preserved. Correct the destination problem and press OK again, or keep a draft copy from the filter library window."
                )
                + "\n\n"
                + str(error),
                parent=self.window,
            )
            # Further edits must remain detached from the retained accepted draft.
            self.filter = FilterList.detached_filter(self.namespace, self.original)
            self.draw_rules()
            return
        publish_library(self.filterdb, self.uistate, self.namespace)
        try:
            if self.update:
                self.update()
            if self.selection_callback:
                self.selection_callback(self.filterdb, n)
        except Exception:
            log.warning("Saved filter definition could not refresh its caller")
            ErrorDialog(
                _("Filter saved"),
                _(
                    "The definition was saved, but the calling view could not refresh. Reopen that view to use the saved filter."
                ),
                parent=self.window,
            )
        self.close()

    def cb_save_draft_copy(self, button: Gtk.Button) -> None:
        """Include this current draft in a detached copy of the complete library."""
        try:
            if self.filterdb.load_error is not None:
                raise OSError(_("The original library has not been fully loaded."))
            snapshot = FilterList(self.filterdb.file)
            for space, definitions in self.filterdb.filter_namespaces.items():
                for definition in definitions:
                    if definition is not self.original:
                        snapshot.add(
                            space, FilterList.detached_filter(space, definition)
                        )
            draft = FilterList.detached_filter(self.namespace, self.filter)
            name = self.fname.get_text().strip()
            if any(
                f.get_name().strip() == name
                for f in snapshot.get_filters(self.namespace)
            ):
                raise ValueError(_("Choose a unique draft name before saving a copy."))
            draft.set_name(name)
            draft.set_comment(self.comment.get_text().strip())
            val = self.logical.get_active()
            if val in (0, 1, 2):
                draft.set_logical_op(["and", "or", "one"][val])
            draft.set_invert(self.logical_not.get_active())
            snapshot.add(self.namespace, draft)
            snapshot.rename_references(self.namespace, self.original.get_name(), name)
            save_draft_copy(self, snapshot)
        except Exception as error:
            ErrorDialog(
                _("Draft copy could not be prepared"), str(error), parent=self.window
            )

    def cb_move_up(self, button: Gtk.Button) -> None:
        """Move the selected rule earlier in its saved definition order."""
        self.move_rule(-1)

    def cb_move_down(self, button: Gtk.Button) -> None:
        """Move the selected rule later in its saved definition order."""
        self.move_rule(1)

    def move_rule(self, offset: int) -> None:
        """Reorder only the selected detached rule and retain exact selection."""
        _model, node = self.rlist.get_selected()
        if node is None:
            return
        selected = self.rlist.get_object(node)
        rules = self.filter.get_rules()
        index = rules.index(selected)
        target = index + offset
        if 0 <= target < len(rules):
            rules[index], rules[target] = rules[target], rules[index]
            self.draw_rules(selected)

    def on_add_clicked(self, obj):
        try:
            EditRule(
                self.namespace,
                self.dbstate,
                self.uistate,
                self.track,
                self.filterdb,
                None,
                _("Add Rule"),
                self.update_rule,
                self.filter.get_name(),
            )
        except WindowActiveError:
            pass

    def on_edit_clicked(self, obj):
        store, node = self.rlist.get_selected()
        if node:
            d = self.rlist.get_object(node)

            try:
                EditRule(
                    self.namespace,
                    self.dbstate,
                    self.uistate,
                    self.track,
                    self.filterdb,
                    d,
                    _("Edit Rule"),
                    self.update_rule,
                    self.filter.get_name(),
                )
            except WindowActiveError:
                pass

    def update_rule(self, old_rule, new_rule):
        if old_rule is not None:
            index = self.filter.get_rules().index(old_rule)
            self.filter.get_rules()[index] = new_rule
        else:
            self.filter.add_rule(new_rule)
        self.draw_rules(new_rule)

    def on_delete_clicked(self, obj):
        store, node = self.rlist.get_selected()
        if node:
            gfilter = self.rlist.get_object(node)
            self.filter.delete_rule(gfilter)
            self.draw_rules()


# -------------------------------------------------------------------------
#
# ShowResults
#
# -------------------------------------------------------------------------
class ShowResults(ManagedWindow):
    def __init__(
        self, db, uistate, track, handle_list, filtname, namespace, dbstate=None
    ):
        ManagedWindow.__init__(self, uistate, track, self)

        self.db = db
        self.filtname = filtname
        self.namespace = namespace
        self.dbstate = dbstate
        self._closed = False
        self._valid = True
        self._source = None
        self._connections = []
        self._handles = iter(handle_list)
        self._pending = []
        self._rows = None
        self._staged_model = Gtk.ListStore(str, str, str)
        self._result_count = 0
        self.define_glade(
            "test",
            RULE_GLADE,
        )
        self.set_window(
            self.get_widget("test"), self.get_widget("test_title"), _("Filter Test")
        )
        self.setup_configs("interface.showresults", 450, 400)

        render = Gtk.CellRendererText()

        self.tree = self.get_widget("list")
        self.model = Gtk.ListStore(str, str, str)
        self.tree.set_model(self.model)
        self.tree.set_search_column(0)
        self.tree.get_accessible().set_name(
            _("Exact records matched by the native filter")
        )

        column_n = Gtk.TreeViewColumn(_("Name"), render, text=0)
        column_n.set_sort_column_id(0)
        self.tree.append_column(column_n)

        column_n = Gtk.TreeViewColumn(_("ID"), render, text=1)
        column_n.set_sort_column_id(1)
        self.tree.append_column(column_n)

        self.get_widget("test_close").connect("clicked", self.close)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_text(
            _(
                "Reading exact matched records. Cancel stops this reader without changing the tree."
            )
        )
        self.details = Gtk.Label(xalign=0)
        self.details.set_line_wrap(True)
        self.details.set_selectable(True)
        content = self.window.get_content_area()
        content.pack_start(self.status, False, False, 6)
        content.pack_start(self.details, False, False, 6)
        self.open_button = Gtk.Button(label=_("Open record"))
        self.open_button.connect("clicked", self.cb_open_record)
        self.cancel_button = Gtk.Button(label=_("Cancel reading"))
        self.cancel_button.connect("clicked", self.cb_cancel)
        self.window.get_action_area().pack_start(self.open_button, False, False, 0)
        self.window.get_action_area().pack_start(self.cancel_button, False, False, 0)
        self.tree.get_selection().connect("changed", self.cb_selection)
        self.tree.connect("row-activated", self.cb_open_record)
        self.cb_selection(None)
        if dbstate is not None:
            self._connections.append(
                (dbstate, dbstate.connect("database-changed", self.cb_tree_changed))
            )
            for kind in _TITLES:
                for operation in ("add", "update", "delete", "rebuild"):
                    signal = "%s-%s" % (kind.lower(), operation)
                    if signal in getattr(db, "__signals__", {}):
                        self._connections.append(
                            (db, db.connect(signal, self.cb_records_changed))
                        )
        self._connections.append(
            (uistate, uistate.connect("nameformat-changed", self.cb_records_changed))
        )
        self.show()
        if self.same_tree() and self._valid:
            self._source = GLib.idle_add(self.cb_read_batch)

    def same_tree(self) -> bool:
        """Require the result's original open tree before reading or opening records."""
        return (
            not self._closed
            and self.db.is_open()
            and (
                self.dbstate is None
                or self.dbstate.db is self.db
                and self.dbstate.is_open()
            )
        )

    def cb_read_batch(self) -> bool:
        """Build a complete detached record list in short native GTK slices."""
        if not self.same_tree() or not self._valid:
            self._source = None
            return False
        try:
            deadline = monotonic() + 0.015
            for _operation in range(64):
                if self._rows is not None:
                    try:
                        _sortname, name, gid, target = next(self._rows)
                        self._staged_model.append([name, gid, target])
                    except StopIteration:
                        self.model = self._staged_model
                        self.tree.set_model(self.model)
                        self.status.set_text(
                            _(
                                "Filter: %(filter)s\n%(count)d matched records. This is a captured read-only result; Open record uses the original native editor."
                            )
                            % {"filter": self.filtname, "count": self._result_count}
                        )
                        self._pending.clear()
                        self._rows = None
                        self._source = None
                        self.cancel_button.set_sensitive(False)
                        self.cb_selection(None)
                        return False
                    if monotonic() >= deadline:
                        break
                    continue
                try:
                    handle = next(self._handles)
                except StopIteration:
                    self._pending.sort(key=lambda row: glocale.sort_key(row[0]))
                    self._result_count = len(self._pending)
                    self._rows = iter(self._pending)
                    continue
                sortname, _target = self.sort_val_from_handle(handle)
                name, gid = self.get_name_id(handle)
                self._pending.append((sortname, name, gid, handle))
                if monotonic() >= deadline:
                    break
            return True
        except Exception:
            log.warning("Could not finish the native filter result reader")
            self._source = None
            self._pending.clear()
            self._rows = None
            self._staged_model = Gtk.ListStore(str, str, str)
            self._handles = iter(())
            self.status.set_text(
                _(
                    "The matched-record reader could not finish. Run Test again to create a complete result."
                )
            )
            self.cancel_button.set_sensitive(False)
            return False

    def cb_cancel(self, *args: Any) -> None:
        """Release unpublished row data without changing complete result windows."""
        if self._source is not None:
            GLib.source_remove(self._source)
            self._source = None
        self._handles = iter(())
        self._pending.clear()
        self._rows = None
        if self._staged_model is not self.model:
            self._staged_model.clear()
        self.cancel_button.set_sensitive(False)
        self.status.set_text(
            _("Record reading was cancelled. Run Test again when ready.")
        )

    def cb_selection(self, *args: Any) -> None:
        """Expose literal names and identifiers for the exact selected handle."""
        model, node = self.tree.get_selection().get_selected()
        available = node is not None and self._valid and self.same_tree()
        self.open_button.set_sensitive(
            available and self.dbstate is not None and not self.uistate.busy
        )
        self.details.set_text(
            _("Record type: %(type)s\nName: %(name)s\nRecord ID: %(id)s")
            % {
                "type": _TITLES[self.namespace],
                "name": model[node][0],
                "id": model[node][1],
            }
            if node is not None
            else _("Select a matched record to inspect its exact identity.")
        )

    def cb_open_record(self, *args: Any) -> None:
        """Re-resolve the selected handle through the full native record editor."""
        model, node = self.tree.get_selection().get_selected()
        if (
            node is None
            or not self._valid
            or not self.same_tree()
            or self.dbstate is None
            or self.uistate.busy
        ):
            return
        handle = model[node][2]
        try:
            record = GenericFilterFactory(self.namespace)().get_object(self.db, handle)
            if record is None:
                self.status.set_text(
                    _("The selected record is no longer available. Run Test again.")
                )
                return
            edit_object(self.dbstate, self.uistate, self.namespace, handle)
        except WindowActiveError:
            return
        except Exception:
            log.warning("Could not open the exact native filter result")
            self.status.set_text(_("The selected record could not be opened."))

    def cb_records_changed(self, *args: Any) -> None:
        """Retain completed captured rows while retiring stale saved-record actions."""
        self.cb_cancel()
        self._valid = False
        self.status.set_text(
            _(
                "Saved records or their display changed. Captured rows remain readable; run Test again for current results."
            )
        )
        self.cb_selection(None)

    def cb_tree_changed(self, *args: Any) -> None:
        """Erase private results when their original tree closes or changes."""
        if not self.same_tree():
            self.cb_cancel()
            self.model.clear()
            self.filtname = ""
            self._valid = False
            self.details.set_text("")
            self.status.set_text(
                _(
                    "The original tree is no longer open. Its private filter results have been cleared."
                )
            )
            self.open_button.set_sensitive(False)

    def close(self, *args: Any) -> None:
        """Release idle work and every result-owned signal before native closure."""
        if self._closed:
            return
        self.cb_cancel()
        self._closed = True
        for owner, handler in self._connections:
            owner.disconnect(handler)
        self._connections.clear()
        self.model.clear()
        self.details.set_text("")
        ManagedWindow.close(self, *args)

    def get_name_id(self, handle: AnyHandle) -> tuple[str, str]:
        """Read the original namespace's literal display name and Gramps ID."""
        if self.namespace == "Person":
            person = self.db.get_person_from_handle(handle)
            name = _nd.sorted(person)
            gid = person.get_gramps_id()
        elif self.namespace == "Family":
            family = self.db.get_family_from_handle(handle)
            name = family_name(family, self.db)
            gid = family.get_gramps_id()
        elif self.namespace == "Event":
            event = self.db.get_event_from_handle(handle)
            name = event.get_description()
            gid = event.get_gramps_id()
        elif self.namespace == "Source":
            source = self.db.get_source_from_handle(handle)
            name = source.get_title()
            gid = source.get_gramps_id()
        elif self.namespace == "Citation":
            citation = self.db.get_citation_from_handle(handle)
            name = citation.get_page()
            gid = citation.get_gramps_id()
        elif self.namespace == "Place":
            place = self.db.get_place_from_handle(handle)
            name = _pd.display(self.db, place)
            gid = place.get_gramps_id()
        elif self.namespace == "Media":
            obj = self.db.get_media_from_handle(handle)
            name = obj.get_description()
            gid = obj.get_gramps_id()
        elif self.namespace == "Repository":
            repo = self.db.get_repository_from_handle(handle)
            name = repo.get_name()
            gid = repo.get_gramps_id()
        elif self.namespace == "Note":
            note = self.db.get_note_from_handle(handle)
            name = note.get_preview()
            gid = note.get_gramps_id()
        elif self.namespace == "DNATest":
            dnatest = self.db.get_dnatest_from_handle(handle)
            name = dnatest.account_name
            gid = dnatest.get_gramps_id()
        elif self.namespace == "DNAMatch":
            dnamatch = self.db.get_dnamatch_from_handle(handle)
            name = dnamatch.get_gramps_id()
            gid = dnamatch.get_gramps_id()
        return (name, gid)

    def sort_val_from_handle(self, handle: AnyHandle) -> tuple[str, AnyHandle]:
        """Retain the original namespace-specific initial result ordering."""
        if self.namespace == "Person":
            name = self.db.get_person_from_handle(handle).get_primary_name()
            sortname = _nd.sort_string(name)
        elif self.namespace == "Family":
            sortname = family_name(self.db.get_family_from_handle(handle), self.db)
        elif self.namespace == "Event":
            sortname = self.db.get_event_from_handle(handle).get_description()
        elif self.namespace == "Source":
            sortname = self.db.get_source_from_handle(handle).get_title()
        elif self.namespace == "Citation":
            sortname = self.db.get_citation_from_handle(handle).get_page()
        elif self.namespace == "Place":
            place = self.db.get_place_from_handle(handle)
            sortname = _pd.display(self.db, place)
        elif self.namespace == "Media":
            sortname = self.db.get_media_from_handle(handle).get_description()
        elif self.namespace == "Repository":
            sortname = self.db.get_repository_from_handle(handle).get_name()
        elif self.namespace == "Note":
            gid = self.db.get_note_from_handle(handle).get_gramps_id()
            sortname = gid
        elif self.namespace == "DNATest":
            sortname = self.db.get_dnatest_from_handle(handle).account_name
        elif self.namespace == "DNAMatch":
            sortname = self.db.get_dnamatch_from_handle(handle).get_gramps_id()
        return (sortname, handle)


# -------------------------------------------------------------------------
#
# FilterEditor
#
# -------------------------------------------------------------------------
class FilterEditor(ManagedWindow):
    def __init__(
        self, namespace: str, filterdb: str, dbstate: "DbState", uistate: "DisplayState"
    ) -> None:
        """Open the saved filter definitions for the selected namespace."""
        ManagedWindow.__init__(self, uistate, [], FilterEditor)
        self.dbstate = dbstate
        self.db = dbstate.db
        self.filterdb = FilterList(filterdb)
        self.filterdb.load()
        self.namespace = namespace

        self.define_glade("filter_list", RULE_GLADE)
        self.edit = self.get_widget("filter_list_edit")
        self.clone = self.get_widget("filter_list_clone")
        self.delete = self.get_widget("filter_list_delete")
        self.test = self.get_widget("filter_list_test")

        self.edit.set_sensitive(False)
        self.clone.set_sensitive(False)
        self.delete.set_sensitive(False)
        self.test.set_sensitive(False)

        objectlist = self.get_widget("filters")
        self.filter_list = PersistentTreeView(self.uistate, "filt_list")
        scrolledwindow = self.get_widget("scrolledwindow2")
        scrolledwindow.remove(objectlist)
        scrolledwindow.add(self.filter_list)

        self.set_window(
            self.get_widget("filter_list"),
            self.get_widget("filter_list_title"),
            _TITLES[self.namespace],
        )
        self.setup_configs("interface.filter-editor", 400, 350)

        self.edit.connect("clicked", self.edit_filter)
        self.clone.connect("clicked", self.clone_filter)
        self.test.connect("clicked", self.test_clicked)
        self.delete.connect("clicked", self.delete_filter)

        self.connect_button("filter_list_help", self.help_clicked)
        self.connect_button("filter_list_close", self.close)
        self.connect_button("filter_list_add", self.add_new_filter)

        self._closed = False
        self._testing = False
        self.status = self.get_widget("label30")
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        actions = Gtk.Box(spacing=6)
        for label, callback in (
            (_("Save retained changes"), self.cb_save),
            (_("Save draft copy…"), self.cb_save_draft_copy),
            (_("Reload library…"), self.cb_reload),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", callback)
            actions.pack_start(button, False, False, 0)
        self.window.get_content_area().pack_start(actions, False, False, 4)
        self.add_button = self.get_widget("filter_list_add")

        self.clist = ListModel(
            self.filter_list,
            [(_("Filter"), 0, 150), (_("Comment"), 1, 150)],
            self.filter_select_row,
            self.edit_filter,
        )
        self.draw_filters()
        self._set_size()
        self.filter_list.restore_column_size()
        self.get_window().set_tooltip_text(
            _(
                "Accepted definitions are saved immediately. Cancel leaves the original definition unchanged."
            )
        )
        self.show()

    def build_menu_names(self, obj):
        return (_("Custom Filter Editor"), _("Custom Filter Editor"))

    def help_clicked(self, obj):
        """Display the relevant portion of Gramps manual"""
        display_help(webpage=WIKI_HELP_PAGE, section=WIKI_HELP_SEC3)

    def filter_select_row(self, obj):
        store, node = self.clist.get_selected()
        if node and not self._testing and self.filterdb.load_error is None:
            filt = self.clist.get_object(node)
            writable = filt in self.filterdb.filter_namespaces.get(self.namespace, [])
            self.edit.set_sensitive(writable)
            self.clone.set_sensitive(True)
            self.delete.set_sensitive(writable)
            self.test.set_sensitive(self.dbstate.is_open())
        else:
            self.edit.set_sensitive(False)
            self.clone.set_sensitive(False)
            self.delete.set_sensitive(False)
            self.test.set_sensitive(False)

    def close(self, *obj):
        if self._testing:
            return True
        if self.filterdb.dirty and not self.persist_library():
            return True
        self._closed = True
        ManagedWindow.close(self, *obj)
        return False

    def persist_library(self) -> bool:
        """Publish reload notifications only after the complete library is saved."""
        try:
            self.filterdb.save()
        except Exception as error:
            self.status.set_text(
                _(
                    "Changes remain in this window and have not been saved. Save a separate draft copy before reloading a changed library."
                )
                + "\n"
                + str(error)
            )
            return False
        publish_library(self.filterdb, self.uistate, self.namespace)
        self.status.set_text(_("The complete filter library has been saved."))
        return True

    def cb_save(self, button: Gtk.Button) -> None:
        """Retry retained definitions after an actual destination repair."""
        if not self._testing:
            self.persist_library()

    def cb_save_draft_copy(self, button: Gtk.Button) -> None:
        """Keep every accepted namespace in a separately chosen draft file."""
        if not self._testing:
            save_draft_copy(self, self.filterdb)

    def cb_reload(self, button: Gtk.Button) -> None:
        """Request an explicit reload without silently discarding accepted drafts."""
        if self._testing:
            return
        if self.filterdb.dirty:
            QuestionDialog(
                _("Reload the shared filter library?"),
                _(
                    "This replaces retained accepted changes in this window with the current saved library. Save a separate draft copy first if you want to keep those changes."
                ),
                _("Reload library"),
                self.reload_library,
                parent=self.window,
            )
        else:
            self.reload_library()

    def reload_library(self) -> None:
        """Replace the working library only after a complete successful read."""
        if any(
            isinstance(item, EditFilter) and item.filterdb is self.filterdb
            for item in self.uistate.gwm.id2item.values()
        ):
            self.status.set_text(
                _(
                    "Close definition drafts before reloading their shared library. Unaccepted edits stay in those definition windows."
                )
            )
            return
        replacement = FilterList(self.filterdb.file)
        replacement.load()
        if replacement.load_error is not None:
            self.status.set_text(
                _(
                    "The library could not be fully loaded. Existing definitions and drafts remain intact."
                )
                + "\n"
                + str(replacement.load_error)
            )
            return
        self.filterdb = replacement
        self.draw_filters()

    def draw_filters(self, selected_name: str | None = None) -> None:
        """Retain the exact selected definition through library presentation changes."""
        _model, node = self.clist.get_selected()
        if selected_name is None and node is not None:
            selected_name = self.clist.get_object(node).get_name()
        self.clist.clear()
        for f in self.filterdb.get_filters(self.namespace):
            self.clist.add(
                [f.get_name(), f.get_comment()], f, select=f.get_name() == selected_name
            )
        self.add_button.set_sensitive(
            self.filterdb.load_error is None and not self._testing
        )
        self.status.set_text(
            _(
                "The library could not be fully loaded. Its existing file is protected. Restore missing add-ons or correct the file, then Reload library."
            )
            + "\n"
            + str(self.filterdb.load_error)
            if self.filterdb.load_error is not None
            else _(
                "Accept a definition to save it. Cancelling a definition discards its unaccepted rule edits."
            )
        )

    def cb_definition_accepted(self) -> None:
        """Select the newly accepted or replaced definition after persistence."""
        definitions = self.filterdb.filter_namespaces.get(self.namespace, [])
        self.draw_filters(definitions[-1].get_name() if definitions else None)

    def add_new_filter(self, obj):
        the_filter = GenericFilterFactory(self.namespace)()
        EditFilter(
            self.namespace,
            self.dbstate,
            self.uistate,
            self.track,
            the_filter,
            self.filterdb,
            self.cb_definition_accepted,
        )

    def edit_filter(self, obj):
        store, node = self.clist.get_selected()
        if node:
            gfilter = self.clist.get_object(node)
            EditFilter(
                self.namespace,
                self.dbstate,
                self.uistate,
                self.track,
                gfilter,
                self.filterdb,
                self.cb_definition_accepted,
            )

    def clone_filter(self, obj):
        store, node = self.clist.get_selected()
        if node:
            old_filter = self.clist.get_object(node)
            the_filter = FilterList.detached_filter(self.namespace, old_filter)
            the_filter.set_name("")
            EditFilter(
                self.namespace,
                self.dbstate,
                self.uistate,
                self.track,
                the_filter,
                self.filterdb,
                self.cb_definition_accepted,
            )

    def test_clicked(self, obj):
        from gramps.gen import filters as filter_module

        store, node = self.clist.get_selected()
        if not node or self._testing or self.uistate.busy or not self.dbstate.is_open():
            return
        if self.filterdb.load_error is not None:
            return
        if self.filterdb.dirty and not self.persist_library():
            return
        self.db = self.dbstate.db
        selected = self.clist.get_object(node)
        filt = FilterList.detached_filter(self.namespace, selected)
        self._testing = True
        self.add_button.set_sensitive(False)
        self.filter_select_row(None)
        self.status.set_text(
            _(
                "Evaluating the native filter. Rule preparation must finish before the result reader opens."
            )
        )
        self.uistate.set_busy_cursor(True)
        prepared = []
        seen = set()
        library = filter_module.CustomFilters
        completed = False
        try:
            definitions = [filt]
            if library is not None:
                for space in set(_TITLES) | set(library.filter_namespaces):
                    definitions.extend(library.get_filters_dict(space).values())
            for definition in definitions:
                for rule in definition.get_rules():
                    if id(rule) not in seen:
                        prepared.append((rule, rule.nrprepare))
                        seen.add(id(rule))
            handle_list = filt.apply(self.db, self.get_all_handles())
            completed = True
            if self.dbstate.db is not self.db or not self.dbstate.is_open():
                return
            ShowResults(
                self.db,
                self.uistate,
                [],
                handle_list,
                filt.get_name(),
                self.namespace,
                dbstate=self.dbstate,
            )
            self.status.set_text(
                _(
                    "The native filter completed. Its independent result reader belongs to this tree."
                )
            )
        except FilterError as error:
            first, second = error.messages()
            ErrorDialog(first, second, parent=self.window)
        except Exception:
            log.warning("Native custom-filter evaluation could not finish")
            self.status.set_text(
                _(
                    "The native filter could not finish. Previous complete result windows remain available."
                )
            )
        finally:
            if not completed:
                for rule, original_count in prepared:
                    try:
                        while rule.nrprepare > original_count:
                            rule.requestreset()
                    except Exception:
                        log.warning(
                            "An interrupted native filter rule could not release its preparation state"
                        )
            self._testing = False
            self.uistate.set_busy_cursor(False)
            self.add_button.set_sensitive(self.filterdb.load_error is None)
            self.filter_select_row(None)

    def delete_filter(self, obj):
        store, node = self.clist.get_selected()
        if node and not self._testing:
            gfilter = self.clist.get_object(node)
            if gfilter not in self.filterdb.filter_namespaces.get(self.namespace, []):
                return
            affected = self.filterdb.dependent_filters(self.namespace, gfilter)
            inventory = "\n".join(
                "%s: %s" % (_TITLES.get(space, space), filt.get_name())
                for space, filt in affected
            )
            QuestionDialog(
                _("Delete these filter definitions?"),
                _(
                    "This removes the selected definition and all declared dependent filters, including other record types. It does not delete tree records."
                )
                + "\n\n"
                + inventory,
                _("Delete definitions"),
                lambda: self.cb_delete_definitions(gfilter, affected),
                parent=self.window,
            )

    def cb_delete_definitions(self, filt: Any, affected: list[tuple[str, Any]]) -> None:
        """Delete the confirmed dependency inventory without following selection changes."""
        current = self.filterdb.dependent_filters(self.namespace, filt)
        if self._testing or self._closed or current != affected:
            self.status.set_text(
                _("The filter dependencies changed. Review the deletion again.")
            )
            return
        for space, definition in affected:
            definitions = self.filterdb.filter_namespaces.get(space, [])
            if definition not in definitions:
                self.status.set_text(
                    _(
                        "A confirmed definition is no longer available. Review the deletion again."
                    )
                )
                return
        for space, definition in affected:
            self.filterdb.filter_namespaces[space].remove(definition)
        self.filterdb._cached.clear()
        self.filterdb.dirty = True
        self.draw_filters()
        self.persist_library()

    def _do_delete_selected_filter(self):
        store, node = self.clist.get_selected()
        if node:
            gfilter = self.clist.get_object(node)
            self._do_delete_filter(self.namespace, gfilter)
            self.draw_filters()

    def _do_delete_filter(self, space, gfilter):
        for owner_space, filt in self.filterdb.dependent_filters(space, gfilter):
            self.filterdb.filter_namespaces[owner_space].remove(filt)
        self.filterdb._cached.clear()
        self.filterdb.dirty = True

    def _find_dependent_filters(self, space, gfilter, filter_set):
        """
        This method recursively calls itself to find all filters that
        depend on the given filter, either directly through one of the rules,
        or through the chain of dependencies.

        The filter_set is amended with the found filters.
        """
        filter_set.update(self.filterdb.dependent_filters(space, gfilter))

    def get_all_handles(self):
        """Use the namespace's native inventory, including DNA Tests and Matches."""
        return GenericFilterFactory(self.namespace)().get_all_handles(self.db)

    def clean_after_rename(self, space, old_name, new_name):
        """Retain the exact dependency hook for callers with accepted local renames."""
        self.filterdb.rename_references(space, old_name, new_name)

    def check_recursive_filters(self, space, name):
        return bool(self.filterdb.references(space, name))
