#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2003-2007  Donald N. Allingham
# Copyright (C) 2007-2008  Brian G. Matherly
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2011-2016  Paul Franklin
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

# Written by Alex Roitman,
# largely based on the BaseDoc classes by Don Allingham

"""the non-UI-specific (i.e. common, shared) classes for books"""

# -------------------------------------------------------------------------
#
# Standard Python modules
#
# -------------------------------------------------------------------------
import copy
import hashlib
import locale
import os
import tempfile
from io import StringIO
from typing import Any

# ------------------------------------------------------------------------
#
# Set up logging
#
# ------------------------------------------------------------------------
import logging

LOG = logging.getLogger(".Book")

# -------------------------------------------------------------------------
#
# SAX interface
#
# -------------------------------------------------------------------------
from xml.sax import make_parser, handler
from xml.sax.saxutils import quoteattr
from xml.sax.xmlreader import AttributesImpl

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ...const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from ...const import USER_DATA
from ...utils.configmanager import preserve_config_permissions, replace_config_file
from ...utils.cast import get_type_converter_by_name, type_name
from ..docgen import StyleSheet, StyleSheetList
from .. import BasePluginManager
from . import book_categories

# ------------------------------------------------------------------------
#
# Private Constants
#
# ------------------------------------------------------------------------
_UNSUPPORTED = _("Unsupported")


def copy_book_value(
    value: Any,
    option_name: str,
    copies: dict[int, Any] | None = None,
    active: set[int] | None = None,
) -> Any:
    """Detach plain option values without copying a plugin, database or service."""
    if type(value) in (str, int, float, bool, bytes, type(None)):
        return value
    if type(value) not in (list, tuple, dict, set, frozenset):
        raise ValueError(
            _("Book option '%(option)s' has an unsupported value type: %(type)s")
            % {"option": option_name, "type": type(value).__name__}
        )
    if copies is None:
        copies = {}
    if active is None:
        active = set()
    identity = id(value)
    if identity in active:
        raise ValueError(_("Book option '%s' contains a cyclic value.") % option_name)
    if identity in copies:
        return copies[identity]
    active.add(identity)
    try:
        if type(value) is dict:
            result = {
                copy_book_value(key, option_name, copies, active): copy_book_value(
                    item, option_name, copies, active
                )
                for key, item in value.items()
            }
        else:
            entries = [
                copy_book_value(item, option_name, copies, active) for item in value
            ]
            result = type(value)(entries)
        copies[identity] = result
        return result
    finally:
        active.remove(identity)


# ------------------------------------------------------------------------
#
# Book Item class
#
# ------------------------------------------------------------------------
class BookItem:
    """
    Interface into the book item -- a smallest element of the book.
    """

    def __init__(self, dbase, name):
        """
        Create a new empty BookItem.
        TODO: it should be possible to make a non-empty BookItem, a copy

        name:   the book item is retrieved
                from the book item registry using name for lookup
        """
        self.dbase = dbase
        self.style_name = "default"
        pmgr = BasePluginManager.get_instance()

        for pdata in pmgr.get_reg_bookitems():
            if pdata.id == name:
                self.translated_name = pdata.name
                if not pdata.supported:
                    self.category = _UNSUPPORTED
                else:
                    self.category = book_categories[pdata.category]
                mod = pmgr.load_plugin(pdata)
                self.write_item = getattr(mod, pdata.reportclass)
                self.name = pdata.id
                oclass = getattr(mod, pdata.optionclass)
                self.option_class = oclass(self.name, self.dbase)
                self.option_class.load_previous_values()

    def get_name(self):
        """
        Return the name of the item.
        """
        return self.name

    def get_translated_name(self):
        """
        Return the translated name of the item.
        """
        return self.translated_name

    def get_category(self):
        """
        Return the category of the item.
        """
        return self.category

    def get_write_item(self):
        """
        Return the report-writing function of the item.
        """
        return self.write_item

    def set_style_name(self, style_name):
        """
        Set the style name for the item.

        style_name: name of the style to set.
        """
        self.style_name = style_name

    def get_style_name(self):
        """
        Return the style name of the item.
        """
        return self.style_name

    def set_option_values(self, values: dict[str, Any]) -> None:
        """Apply detached values through the native handler and menu setters."""
        copied = {name: copy_book_value(value, name) for name, value in values.items()}
        options = self.option_class.handler.options_dict
        menu = self.option_class.menu
        for name, value in copied.items():
            options[name] = value
            menu_option = menu.get_option_by_name(name)
            if menu_option is not None:
                menu_option.set_value(value)


# ------------------------------------------------------------------------
#
# Book class
#
# ------------------------------------------------------------------------
class Book:
    """
    Interface into the user-defined Book -- a collection of book items.
    """

    def __init__(self, obj: "Book | None" = None, exact_copy: bool = True) -> None:
        """
        Create a new empty Book.

        @param obj:         if not None, creates the Book from obj, from the
                            items in obj, instead of creating an empty Book.
        @type obj:          a :class:`.Book` instance
        @param exact_copy:  if True (and obj is not None) the exact same
                            BookItem objects will be in the new Book;
                            if False (and obj is not None) the same number
                            and same type of BookItem objects will be created
        @type exact_copy:   boolean
        """

        self.name = ""  # this is tested for, in several places
        self.dbname = ""
        self.paper_name = None
        self.paper_orientation = None
        self.paper_metric = None
        self.paper_custom_size = None
        self.paper_margins = None
        self.paper_format = None
        self.paper_output = None
        self.item_list = []
        if obj:
            if exact_copy:
                self.item_list = obj.item_list
            else:
                # Capture all values before invoking any report/add-on constructor.
                settings = {
                    key: copy_book_value(getattr(obj, key), key)
                    for key in (
                        "name",
                        "dbname",
                        "paper_name",
                        "paper_orientation",
                        "paper_metric",
                        "paper_custom_size",
                        "paper_margins",
                        "paper_format",
                        "paper_output",
                    )
                }
                sections = [
                    (
                        item.dbase,
                        item.get_name(),
                        {
                            name: copy_book_value(value, name)
                            for name, value in item.option_class.handler.options_dict.items()
                        },
                        item.get_style_name(),
                    )
                    for item in list(obj.get_item_list())
                ]
                for key, value in settings.items():
                    setattr(self, key, value)
                for dbase, name, options, style_name in sections:
                    new_item = BookItem(dbase, name)
                    new_item.set_option_values(options)
                    new_item.set_style_name(style_name)
                    self.item_list.append(new_item)

    def set_name(self, name):
        """
        Set the name of the book.

        name:   the name to set.
        """
        self.name = name

    def get_name(self):
        """
        Return the name of the book.
        """
        return self.name

    def get_dbname(self):
        """
        Return the name of the database file used for the book.
        """
        return self.dbname

    def set_dbname(self, name):
        """
        Set the name of the database file used for the book.

        name:   a filename to set.
        """
        self.dbname = name

    def clear(self):
        """
        Clears the contents of the book.
        """
        self.item_list = []

    def append_item(self, item):
        """
        Add an item to the book.

        item:   an item to append.
        """
        self.item_list.append(item)

    def insert_item(self, index, item):
        """
        Inserts an item into the given position in the book.

        index:  a position index.
        item:   an item to append.
        """
        self.item_list.insert(index, item)

    def pop_item(self, index):
        """
        Pop an item from given position in the book.

        index:  a position index.
        """
        return self.item_list.pop(index)

    def get_item(self, index):
        """
        Return an item at a given position in the book.

        index:  a position index.
        """
        return self.item_list[index]

    def set_item(self, index, item):
        """
        Set an item at a given position in the book.

        index:  a position index.
        item:   an item to set.
        """
        self.item_list[index] = item

    def get_item_list(self):
        """
        Return list of items in the current book.
        """
        return self.item_list

    def set_paper_name(self, paper_name):
        """
        Set the paper name for the Book.
        @param paper_name: name of the paper to set.
        @type paper_name: str
        """
        self.paper_name = paper_name

    def get_paper_name(self):
        """
        Return the paper name of the Book.
        @returns: returns the paper name
        @rtype: str
        """
        return self.paper_name

    def set_orientation(self, orientation):
        """
        Set the paper orientation for the Book.
        @param orientation: orientation to set. Possible values are
            PAPER_LANDSCAPE or PAPER_PORTRAIT
        @type orientation: int
        """
        self.paper_orientation = orientation

    def get_orientation(self):
        """
        Return the paper orientation for the Book.
        @returns: returns the selected orientation. Valid values are
            PAPER_LANDSCAPE or PAPER_PORTRAIT
        @rtype: int
        """
        return self.paper_orientation

    def set_paper_metric(self, paper_metric):
        """
        Set the paper metric for the Book.
        @param paper_metric: whether to use metric.
        @type paper_metric: boolean
        """
        self.paper_metric = paper_metric

    def get_paper_metric(self):
        """
        Return the paper metric of the Book.
        @returns: returns whether to use metric
        @rtype: boolean
        """
        return self.paper_metric

    def set_custom_paper_size(self, paper_size):
        """
        Set the custom paper size for the Book.
        @param paper_size: paper size to set in cm.
        @type paper_size: [float, float]
        """
        self.paper_custom_size = copy.copy(paper_size)

    def get_custom_paper_size(self):
        """
        Return the custom paper size for the Book.
        @returns: returns the custom paper size in cm
        @rtype: [float, float]
        """
        return self.paper_custom_size

    def set_margins(self, margins):
        """
        Set the paper margins for the Book.
        @param margins: margins to set. Possible values are floats in cm
        @type margins: [float, float, float, float]
        """
        self.paper_margins = copy.copy(margins)

    def get_margins(self):
        """
        Return the paper margins for the Book.
        @returns margins: returns the margins, floats in cm
        @rtype margins: [float, float, float, float]
        """
        return copy.copy(self.paper_margins)

    def set_margin(self, pos, value):
        """
        Set a paper margin for the Book.
        @param pos: Position of margin [left, right, top, bottom]
        @param value: floating point in cm
        @type pos: int
        @type value: float
        """
        self.paper_margins[pos] = value

    def get_margin(self, pos):
        """
        Return a paper margin for the Book.
        @param pos: Position of margin [left, right, top, bottom]
        @type pos: int
        @returns: float cm of margin
        @rtype: float
        """
        return self.paper_margins[pos]

    def set_format_name(self, format_name):
        """
        Set the format name for the Book.
        @param format_name: name of the format to set.
        @type format_name: str
        """
        self.paper_format = format_name

    def get_format_name(self):
        """
        Return the format name of the Book.
        @returns: returns the format name
        @rtype: str
        """
        return self.paper_format

    def set_output(self, output):
        """
        Set the output for the Book.
        @param output: name of the output to set.
        @type output: str
        """
        self.paper_output = output

    def get_output(self):
        """
        Return the output of the Book.
        @returns: returns the output name
        @rtype: str
        """
        return self.paper_output


# ------------------------------------------------------------------------
#
# BookList class
#
# ------------------------------------------------------------------------
class BookList:
    """
    Interface into the user-defined list of books.

    BookList is loaded from a specified XML file if it exists.
    """

    def __init__(self, filename, dbase):
        """
        Create a new BookList from the books that may be defined in the
        specified file.

        file:   XML file that contains book items definitions
        """
        self.dbase = dbase
        self.bookmap = {}
        self._needs_saving = None
        self.file = os.path.join(USER_DATA, filename)
        self._load_error = None
        self._file_signature = None
        self.parse()

    def get_load_error(self) -> str | None:
        """Return why the complete saved-book catalogue is unavailable."""
        return self._load_error

    def _read_file_signature(self) -> tuple[str, bytes | None]:
        """Capture the resolved catalogue and exact file contents or absence."""
        target = os.path.realpath(os.path.abspath(self.file))
        try:
            with open(target, "rb") as source:
                return target, hashlib.sha256(source.read()).digest()
        except FileNotFoundError:
            return target, None

    def _check_target_permissions(self, target: str) -> None:
        """Retain direct-write permission and hard-link behaviour before replacement."""
        metadata = os.stat(target)
        if not os.access(target, os.W_OK) or not metadata.st_mode & 0o222:
            raise PermissionError(_("The saved-book file is read-only."))
        if metadata.st_nlink > 1:
            raise OSError(
                _(
                    "The saved-book file has hard links. Use a separate copy before editing it."
                )
            )

    def delete_book(self, name):
        """
        Remove a book from the list. Since each book must have a
        unique name, the name is used to delete the book.

        name:   name of the book to delete
        """
        del self.bookmap[name]

    ## 2/2016 the string "get_book_map" appears nowhere else in gramps
    ##    def get_book_map(self):
    ##        """
    ##        Return the map of names to books.
    ##        """
    ##        return self.bookmap
    ##
    def get_book(self, name):
        """
        Return the Book associated with the name

        name:   name associated with the desired Book.
        """
        return self.bookmap[name]

    def get_book_names(self):
        "Return a list of all the book names in the BookList, sorted"
        return sorted(self.bookmap.keys())

    def set_book(self, name, book):
        """
        Add or replaces a Book in the BookList.

        name:   name associated with the Book to add or replace.
        book:   definition of the book -- a :class:`.Book` instance
        """
        self.bookmap[name] = book

    def set_needs_saving(self, needs_saving):
        """
        Set the needs_saving flag for the BookList.

        @param needs_saving: whether the current BookList needs saving
        @type needs_saving: boolean
        """
        self._needs_saving = needs_saving

    def get_needs_saving(self):
        """
        Return the needs_saving flag of the BookList.

        @returns: returns whether the current BookList needs saving to a file
        @rtype: boolean
        """
        return self._needs_saving

    def save(self) -> None:
        """
        Saves the current BookList to the associated file.
        """
        if self._load_error is not None:
            raise OSError(
                _(
                    "Saved books have not been read completely. Repair the file or restore the required report add-on, then retry reading before saving."
                )
            )
        target, signature = self._read_file_signature()
        if (target, signature) != self._file_signature:
            raise OSError(
                _(
                    "The saved-book file changed outside this window. Restore the original file or reopen Manage Books to read the current saved books before saving."
                )
            )
        if signature is not None:
            self._check_target_permissions(target)

        def quote_attribute(value: Any) -> str:
            """Return an XML attribute value that preserves its text exactly."""
            text = str(value)
            if any(
                char not in "\t\n\r"
                and not (
                    0x20 <= ord(char) <= 0xD7FF
                    or 0xE000 <= ord(char) <= 0xFFFD
                    or 0x10000 <= ord(char) <= 0x10FFFF
                )
                for char in text
            ):
                raise ValueError(
                    _("A book name or option contains a character XML cannot store.")
                )
            return quoteattr(
                text,
                entities={"\t": "&#9;", "\n": "&#10;", "\r": "&#13;"},
            )

        directory = os.path.dirname(target)
        file_descriptor, temporary_path = tempfile.mkstemp(
            prefix=".gramps-booklist-", suffix=".tmp", dir=directory
        )
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as b_f:
                preserve_config_permissions(temporary_path, target)
                b_f.write('<?xml version="1.0" encoding="utf-8"?>\n')
                b_f.write("<booklist>\n")
                for name in sorted(self.bookmap):  # enable a diff of archived copies
                    book = self.get_book(name)
                    b_f.write(
                        "  <book name=%s database=%s>\n"
                        % (quote_attribute(name), quote_attribute(book.get_dbname()))
                    )
                    for item in book.get_item_list():
                        b_f.write(
                            "    <item name=%s trans_name=%s>\n"
                            % (
                                quote_attribute(item.get_name()),
                                quote_attribute(item.get_translated_name()),
                            )
                        )
                        options = item.option_class.handler.options_dict
                        for option_name in sorted(options.keys()):  # enable a diff
                            option_value = options[option_name]
                            if isinstance(option_value, (list, tuple)):
                                b_f.write(
                                    "      <option name=%s value=%s length=%s>\n"
                                    % (
                                        quote_attribute(option_name),
                                        quote_attribute(""),
                                        quote_attribute(len(options[option_name])),
                                    )
                                )
                                for list_index, v in enumerate(option_value):
                                    option_type = type_name(v)
                                    b_f.write(
                                        "        <listitem number=%s type=%s value=%s/>\n"
                                        % (
                                            quote_attribute(list_index),
                                            quote_attribute(option_type),
                                            quote_attribute(v),
                                        )
                                    )
                                b_f.write("      </option>\n")
                            else:
                                option_type = type_name(option_value)
                                b_f.write(
                                    "      <option name=%s type=%s value=%s/>\n"
                                    % (
                                        quote_attribute(option_name),
                                        quote_attribute(option_type),
                                        quote_attribute(option_value),
                                    )
                                )

                        b_f.write(
                            "      <style name=%s/>\n"
                            % quote_attribute(item.get_style_name())
                        )
                        b_f.write("    </item>\n")
                    if book.get_paper_name():
                        b_f.write(
                            "    <paper name=%s/>\n"
                            % quote_attribute(book.get_paper_name())
                        )
                    if book.get_orientation() is not None:  # 0 is legal
                        b_f.write(
                            "    <orientation value=%s/>\n"
                            % quote_attribute(book.get_orientation())
                        )
                    if book.get_paper_metric() is not None:  # 0 is legal
                        b_p_metric = book.get_paper_metric()
                        if isinstance(b_p_metric, bool):
                            b_p_metric = int(b_p_metric)
                        b_f.write(
                            "    <metric value=%s/>\n" % quote_attribute(b_p_metric)
                        )
                    if book.get_custom_paper_size():
                        size = book.get_custom_paper_size()
                        b_f.write(
                            "    <size value=%s/>\n"
                            % quote_attribute("%f %f" % (size[0], size[1]))
                        )
                    if book.get_margins():
                        for pos, margin in enumerate(book.get_margins()):
                            b_f.write(
                                "    <margin number=%s value=%s/>\n"
                                % (
                                    quote_attribute(pos),
                                    quote_attribute("%f" % book.get_margin(pos)),
                                )
                            )
                    if book.get_format_name():
                        b_f.write(
                            "    <format name=%s/>\n"
                            % quote_attribute(book.get_format_name())
                        )
                    if book.get_output():
                        b_f.write(
                            "    <output name=%s/>\n"
                            % quote_attribute(book.get_output())
                        )
                    b_f.write("  </book>\n")

                b_f.write("</booklist>\n")
                b_f.flush()
                os.fsync(b_f.fileno())
            with open(temporary_path, "rb") as staged_file:
                written_signature = hashlib.sha256(staged_file.read()).digest()
            if self._read_file_signature() != self._file_signature:
                raise OSError(
                    _(
                        "The saved-book file changed while saving. Pending book changes remain available."
                    )
                )
            if signature is not None:
                self._check_target_permissions(target)
            replace_config_file(temporary_path, target)
            self._file_signature = (target, written_signature)
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
            except OSError:
                LOG.warning("Unable to remove temporary book list file", exc_info=True)

    def parse(self) -> None:
        """Publish a complete saved catalogue, retaining the previous reading on failure."""
        reader = None
        try:
            target = os.path.realpath(os.path.abspath(self.file))
            try:
                with open(target, "rb") as source:
                    content = source.read()
            except FileNotFoundError:
                self.bookmap.clear()
                self._file_signature = (target, None)
                self._load_error = None
                return
            # Retain bug 10387's legacy system-encoding fallback, before parsing.
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                text = content.decode(locale.getpreferredencoding(False))
            staged = copy.copy(self)
            staged.bookmap = {}
            parser = make_parser()
            parser.setFeature(handler.feature_external_ges, False)
            reader = BookParser(staged, self.dbase)
            parser.setContentHandler(reader)
            parser.parse(StringIO(text))
            if not reader.complete:
                raise ValueError(
                    _("The file does not contain a complete saved-book list.")
                )
            self.bookmap.clear()
            self.bookmap.update(staged.bookmap)
            self._file_signature = (target, hashlib.sha256(content).digest())
            self._load_error = None
        except Exception as error:
            details = [self.file]
            if reader is not None:
                if reader.bname is not None:
                    details.append(_("Book: %s") % reader.bname)
                if reader.iname is not None:
                    details.append(_("Report: %s") % reader.iname)
            details.append(str(error))
            self._load_error = "\n".join(details)
            LOG.warning(
                "Could not read complete saved-book list (%s)", type(error).__name__
            )


# -------------------------------------------------------------------------
#
# BookParser
#
# -------------------------------------------------------------------------
class BookParser(handler.ContentHandler):
    """
    SAX parsing class for the Books XML file.
    """

    def __init__(self, booklist, dbase):
        """
        Create a BookParser class that populates the passed booklist.

        booklist:   BookList to be loaded from the file.
        """
        handler.ContentHandler.__init__(self)
        self.dbase = dbase
        self.booklist = booklist
        self.book = None
        self.item = None
        self.option = None
        self.an_opt_name = None
        self.an_opt_value = None
        self.style = None
        self.bname = None
        self.iname = None
        self.dbname = None
        self.b_p_name = None
        self.b_p_orient = None
        self.b_p_metric = None
        self.b_p_size = None
        self.b_p_margins = None
        self.b_p_format = None
        self.b_p_output = None
        self.stack = []
        self.complete = False
        self.seen_books = set()
        self.option_length = None

    def startElement(self, tag: str, attrs: AttributesImpl) -> None:
        """
        Overridden class that handles the start of a XML element
        """
        parent = self.stack[-1] if self.stack else None
        allowed = {
            None: ("booklist",),
            "booklist": ("book",),
            "book": (
                "item",
                "paper",
                "orientation",
                "metric",
                "size",
                "margin",
                "format",
                "output",
            ),
            "item": ("option", "style"),
            "option": ("listitem",),
        }
        if self.complete or tag not in allowed.get(parent, ()):
            raise ValueError(
                _("The saved-book file contains an unexpected element: %s") % tag
            )
        self.stack.append(tag)
        if tag == "book":
            self.book = Book()
            self.bname = attrs["name"]
            self.iname = None
            if self.bname in self.seen_books:
                raise ValueError(
                    _("The saved-book file repeats a book name: %s") % self.bname
                )
            self.seen_books.add(self.bname)
            self.book.set_name(self.bname)
            self.dbname = attrs["database"]
            self.book.set_dbname(self.dbname)
            self.b_p_name = None
            self.b_p_orient = None
            self.b_p_metric = None
            self.b_p_size = None
            self.b_p_margins = None
            self.b_p_format = None
            self.b_p_output = None
        elif tag == "item":
            self.iname = attrs["name"]
            self.item = BookItem(self.dbase, self.iname)
            if not hasattr(self.item, "option_class"):
                raise ValueError(
                    _("The saved book requires an unavailable report: %s") % self.iname
                )
            self.option = {}
            self.style = "default"
        elif tag == "option":
            self.an_opt_name = attrs["name"]
            if self.an_opt_name in self.option:
                raise ValueError(
                    _("The saved book repeats an option: %s") % self.an_opt_name
                )
            self.option_length = None
            if "length" in attrs:
                self.option_length = int(attrs["length"])
                if self.option_length < 0:
                    raise ValueError(
                        _("A saved-book option has an invalid list length.")
                    )
                self.an_opt_value = []
            else:
                converter = get_type_converter_by_name(attrs["type"])
                self.an_opt_value = converter(attrs["value"])
        elif tag == "listitem":
            if self.option_length is None:
                raise ValueError(
                    _("A saved-book list item has no declared list option.")
                )
            converter = get_type_converter_by_name(attrs["type"])
            self.an_opt_value.append(converter(attrs["value"]))
        elif tag == "style":
            self.style = attrs["name"]
        elif tag == "paper":
            self.b_p_name = attrs["name"]
        elif tag == "orientation":
            self.b_p_orient = int(attrs["value"])
        elif tag == "metric":
            self.b_p_metric = int(attrs["value"])
        elif tag == "size":
            width, height = attrs["value"].split()
            self.b_p_size = [float(width), float(height)]
        elif tag == "margin":
            if self.b_p_margins is None:
                self.b_p_margins = [0.0, 0.0, 0.0, 0.0]
            number = int(attrs["number"])
            if not 0 <= number < len(self.b_p_margins):
                raise ValueError(_("The saved book has an invalid margin position."))
            self.b_p_margins[number] = float(attrs["value"])
        elif tag == "format":
            self.b_p_format = attrs["name"]
        elif tag == "output":
            self.b_p_output = attrs["name"]
        else:
            pass

    def endElement(self, tag: str) -> None:
        """
        Overridden class that handles the end of a XML element
        """
        self.stack.pop()
        if tag == "booklist":
            self.complete = True
        elif tag == "option":
            if (
                self.option_length is not None
                and len(self.an_opt_value) != self.option_length
            ):
                raise ValueError(_("A saved-book option has an incomplete list."))
            self.option[self.an_opt_name] = self.an_opt_value
        elif tag == "item":
            self.item.option_class.handler.options_dict.update(self.option)
            self.item.set_style_name(self.style)
            self.book.append_item(self.item)
        elif tag == "book":
            if self.b_p_name:
                self.book.set_paper_name(self.b_p_name)
            if self.b_p_orient is not None:  # 0 is legal
                self.book.set_orientation(self.b_p_orient)
            if self.b_p_metric is not None:  # 0 is legal
                self.book.set_paper_metric(self.b_p_metric)
            if self.b_p_size:
                self.book.set_custom_paper_size(self.b_p_size)
            if self.b_p_margins:
                self.book.set_margins(self.b_p_margins)
            if self.b_p_format:
                self.book.set_format_name(self.b_p_format)
            if self.b_p_output:
                self.book.set_output(self.b_p_output)
            self.booklist.set_book(self.bname, self.book)


# -------------------------------------------------------------------------
#
# Functions
#
# -------------------------------------------------------------------------
def append_styles(selected_style, item):
    """
    Append the styles for a book item to the stylesheet.
    """
    ihandler = item.option_class.handler

    # Set up default style
    ihandler.set_default_stylesheet_name(item.get_style_name())
    default_style = StyleSheet()
    make_default_style = item.option_class.make_default_style
    make_default_style(default_style)

    # Read all style sheets available for this item
    style_file = ihandler.get_stylesheet_savefile()
    style_list = StyleSheetList(style_file, default_style)

    # Get the selected stylesheet
    style_name = ihandler.get_default_stylesheet_name()
    if style_name not in style_list.get_style_names():
        style_name = "default"
    style_sheet = style_list.get_style_sheet(style_name)

    for this_style_name in style_sheet.get_paragraph_style_names():
        selected_style.add_paragraph_style(
            this_style_name, style_sheet.get_paragraph_style(this_style_name)
        )

    for this_style_name in style_sheet.get_draw_style_names():
        selected_style.add_draw_style(
            this_style_name, style_sheet.get_draw_style(this_style_name)
        )

    for this_style_name in style_sheet.get_table_style_names():
        selected_style.add_table_style(
            this_style_name, style_sheet.get_table_style(this_style_name)
        )

    for this_style_name in style_sheet.get_cell_style_names():
        selected_style.add_cell_style(
            this_style_name, style_sheet.get_cell_style(this_style_name)
        )
