#!/usr/bin/python
# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 Gerald Britton <gerald.britton@gmail.com>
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
HTML operations.

This module exports the Html class

"""

# ------------------------------------------------------------------------
# Python modules
# ------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Callable, Iterator
from types import TracebackType
from typing import Any

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext

# ------------------------------------------------------------------------
#
# Constants
#
# ------------------------------------------------------------------------
__all__ = ["Html"]

# ------------------------------------------------------------------------
#
# XHTML DOCTYPE constants to be used in <!DOCTYPE ... > statements
#
# Reference: https://www.w3.org/QA/2002/04/valid-dtd-list.html
#
# ------------------------------------------------------------------------

_XHTML10_STRICT = (
    '"-//W3C//DTD XHTML 1.0 Strict//EN"\n'
    '\t"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd"'
)
_XTHML10_TRANS = (
    '"-//W3C//DTD XHTML 1.0 Transitional//EN"\n'
    '\t"http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd"'
)
_XHTML10_FRAME = (
    '"-//W3C//DTD XHTML 1.0 Frameset//EN"\n'
    '\t"http://www.w3.org/TR/xhtml1/DTD/xhtml1-frameset.dtd"'
)
_XHTML11 = (
    '"-//W3C//DTD XHTML 1.1//EN"\n' '\t"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd"'
)
_XHTML10_BASIC = (
    '"-//W3C//DTD XHTML Basic 1.0//EN"\n'
    '\t"http://www.w3.org/TR/xhtml-basic/xhtml-basic10.dtd"'
)
_XHTML11_BASIC = (
    '"-//W3C//DTD XHTML Basic 1.1//EN"\n '
    '\t"http://www.w3.org/TR/xhtml-basic/xhtml-basic11.dtd"'
)
_HTML5 = ""

# ------------------------------------------------------------------------
#
# XML Namespace constant for use in <html xmlns=...> tags
#
# ------------------------------------------------------------------------

_XMLNS = "http://www.w3.org/1999/xhtml"

# ------------------------------------------------------------------------
#
# Local constants.
#
# ------------------------------------------------------------------------

# Set of html tags that do not use a complementary closing tag, but close with
# /> instead
_START_CLOSE = set(
    ["area", "base", "br", "frame", "hr", "img", "input", "link", "meta", "param"]
)

# ------------------------------------------------------------------------
#
# Html class.
#
# ------------------------------------------------------------------------


class Html(list[Any]):
    """
    HTML class: Manages a rooted tree of HTML objects
    """

    __slots__ = ["items", "indent", "inline", "close", "cms"]
    indent: bool | None
    inline: bool | None
    close: bool | None

    #
    @staticmethod
    def xmldecl(
        version: float | str = 1.0, encoding: str = "UTF-8", standalone: str = "no"
    ) -> str:
        """
        Build and return an XML declaration statement

        :type  version:    decimal number
        :param version:    version of XML to be used. Defaults to 1.0
        :type  encoding:   string
        :param encoding:   encoding method to be used. Defaults to "UTF-8"
        :type  standalone: string
        :param standalone: "yes" or "no".  Defaults to "no"
        """
        return "<?xml %s %s %s?>" % (
            'version="%s"' % version,
            'encoding="%s"' % encoding,
            'standalone="%s"' % standalone,
        )

    #
    @staticmethod
    def doctype(name: str = "HTML", public: str = "", external_id: str = _HTML5) -> str:
        """
        Build and return a DOCTYPE statement

        :type  name:        string
        :param name:        name of this DOCTYPE. Defaults to "html"
        :type  public:      string
        :param public:      class of this DOCTYPE. Defaults to 'PUBLIC
        :type  external_id: string
        :param external_id: external identifier of this DOCTYPE.
                            Defaults to XHTML 1.0 STRICT
        :type  args:        object
        :param args:        0 or more positional parameters to be added to
                            this DOCTYPE.
        """
        return (
            "<!DOCTYPE %s %s %s"
            % (
                name,
                public,
                external_id,
            )
        ).rstrip() + ">"

    #
    @staticmethod
    def html(
        xmlns: str = _XMLNS,
        lang: str = "en",
        php_session: str | None = None,
        *args: object,
        **keywargs: Any,
    ) -> Html:
        """
        Build and return a properly-formated <html> object

        :type  xmlns: string
        :param xmlns: XML namespace string.
                      Default = 'http://www.w3.org/1999/xhtml'
        :type  lang:  string
        :param lang:  language to be used. Defaul = 'en'
        :rtype:       reference to new Html instance
        :php_session: If we need to have a php session start
        :returns:     reference to the newly-created Html instances
                      for <html> object
        """
        return Html(
            "html",
            indent=False,
            xmlns=xmlns,
            attr='xml:lang="%s" lang="%s"' % ((lang,) * 2),
            php=php_session,
            *args,
            **keywargs,
        )

    #
    @staticmethod
    def head(
        title: str | None = None,
        encoding: str = "utf-8",
        html5: bool = True,
        *args: object,
        **keywargs: Any,
    ) -> Html:
        """
        Build and return a properly-formated <head> object

        :type  title:    string or None
        :param title:    title for HTML page. Default=None. If None no
                         title tag is written
        :type  encoding: string
        :param encoding: encoding to be used. Default = 'utf-8'
        :param html5:    generate html5 syntax. Default = True. Set to False
                         if pre-html5 syntax required
        :rtype:          reference to new Html instance
        :returns:        reference to the newly-created Html instances
                         for <head> object
        """

        head = Html("head", *args, **keywargs)
        if title is not None:
            head += Html("title", title, inline=True, indent=True)
        if html5:
            head += Html("meta", charset=encoding, indent=True)
        else:
            meta1 = 'http-equiv="content-type" content="text/html;charset=%s"'
            meta2 = 'http-equiv="Content-Style-Type" content="text/css"'
            head += Html("meta", attr=meta1 % encoding, indent=True)
            head += Html("meta", attr=meta2, indent=True)
        return head

    #
    @staticmethod
    def page(
        title: str | None = None,
        encoding: str = "utf-8",
        lang: str = "en",
        html5: bool = True,
        cms: bool = False,
        php_session: str | None = None,
        *args: object,
        **keywargs: Any,
    ) -> tuple[Html, Html, Html]:
        """
        This function prepares a new Html class based page and returns

        :type  title:    string
        :param title:    title for HTML page. Default=None
        :type  encoding: string
        :param encoding: encoding to be used. Default = 'utf-8'
        :type  lang:     string
        :param lang:     language to be used. Defaul = 'en'
        :param html5:    generate html5 syntax. Default = True. Set to False
                         if pre-html5 syntax required
        :rtype:          three object references
        :php_session:    the note to include before all html code
        :returns:        references to the newly-created Html instances for
                         page, head and body
        """
        attributes = keywargs.copy()
        namespace = attributes.pop("xmlns", _XMLNS)
        page = Html.html(namespace, lang, php_session, *args, **attributes)
        if html5:
            page.addDOCTYPE(external_id=_HTML5)
        else:
            page.addXML(encoding=encoding)
            page.addDOCTYPE(external_id=_XHTML10_STRICT)
        #
        head = Html.head(
            title,
            encoding,
            html5,
            *args,
            lang=lang,
            indent=False,
            **keywargs,
        )
        #
        if cms:
            body = Html("div", class_="body", indent=False, *args, **keywargs)
        else:
            body = Html("body", indent=False, *args, **keywargs)
        page += (head, body)
        return page, head, body

    #
    def __init__(self, tag: str = "html", *args: object, **keywargs: Any) -> None:
        """
        Class Constructor: Returns a new instance of the Html class

        :type  tag:      string
        :param tag:      The HTML tag. Default is 'html'
        :type  args:     optional positional parameters
        :param args:     0 more positional arguments to be inserted between
                         opening and closing HTML tags.
        :type  indent:   boolean or None
        :param indent:   True  ==> indent this object with respect to its
                                   parent
                         False ==> do not indent this object
                         None  ==> no indent for this object
                                   (use eg for pre tag)
                         Defaults to True
        :type  inline:   boolean
        :param inline:   True  ==> instructs the write() method to output
                                   this object and any child objects as a
                                   single string
                         False ==> output this object and its contents one
                                   string at a time
                         Defaults to False
        :type  close:    boolean or None
        :param close:    True  ==> this tag should be closed normally
                                   e.g. <tag>...</tag>
                         False ==> this tag should be automatically closed
                                   e.g. <tag />
                         None  ==> do not provide any closing for this tag
        :type  keywargs: optional keyword parameters
        :param keywargs: 0 or more keyword=argument pairs that should be
                         copied into the opening tag as keyword="argument"
                         attributes
        :rtype:          object reference
        :returns:        reference to the newly-created Html instance

        For full usage of the Html class with examples, please see the wiki
        page at: https://www.gramps-project.org/wiki/index.php?title=Libhtml
        """
        # Replace super(Html, self) with list
        # Issue with Python 2.6 and reload of plugin
        list.__init__(self, [])  # instantiate object
        attr = ""
        self.indent, self.close, self.inline = True, True, False
        #
        #       Handle keyword arguments passed to this constructor.
        #       Keywords that we process directly are handled.
        #       Keywords we don't recognize are saved for later
        #       addition to the opening tag as attributes.
        #
        phpnote = None
        for keyw, arg in sorted(keywargs.items()):
            if keyw in ["indent", "close", "inline"] and arg in [True, False, None]:
                setattr(self, keyw, arg)
            elif keyw == "attr":  # pass attributes along
                attr += " " + arg
            elif keyw == "php":  # php init session
                phpnote = arg
            elif keyw[-1] == "_":  # avoid Python conflicts
                attr += ' %s="%s"' % (keyw[:-1], arg)  # pass keyword arg along
            else:
                attr += ' %s="%s"' % (keyw, arg)  # pass keyword arg along
        #
        if tag[0] == "<":  # if caller provided preformatted tag?
            self[0:] = [tag]  #   add it in
            self.close = None  #   caller must close the tag
        else:
            if tag in _START_CLOSE:  # if tag in special list
                self.close = False  #   it needs no closing tag
            if phpnote:
                # We need to insert php code before the html tag
                # This is used to initiate a php session.
                htmlhead = phpnote + "<%s%s%s>"
            else:
                htmlhead = "<%s%s%s>"
            begin = htmlhead % (  # build opening tag with attributes
                tag,
                attr,
                ("" if self.close is not False else " /"),
            )
            #
            # Use slice syntax since we don't override slicing
            self[0:] = [begin] + list(args)  # add beginning tag
            if self.close:  # if need closing tab
                self[len(self) :] = ["</%s>" % tag]  # add it on the end

    #
    def __add(self, value: object) -> Html:
        """
        Helper function for +, +=, operators and append() and extend()
        methods

        :type  value: object
        :param value: object to be added

        :rtype:       object reference
        :returns:     reference to object with new value added
        """
        if (
            isinstance(value, Html)
            or not hasattr(value, "__iter__")
            or isinstance(value, str)
        ):
            value = [value]
        index = len(self) - (1 if self.close else 0)
        self[index:index] = value
        return self

    def __iadd__(self, value: object) -> Html:
        """Insert before the closing tag and return this node."""
        return self.__add(value)

    def __add__(self, value: object) -> Html:
        """Retain the report API's in-place addition semantics."""
        return self.__add(value)

    #
    def append(self, value: object) -> None:
        """
        Append a new value
        """
        self.__add(value)

    #
    extend = append

    #
    def replace(self, cur_value: object, value: object) -> None:
        """
        Replace current value with new value

        :type  cur_value: object
        :param cur_value: value of object to be replaced
        :type  value:     object
        :param value:     replacement value

        :rtype:           object reference
        :returns:         reference to object with new value added
        """
        self[self.index(cur_value)] = value

    #
    def __sub__(self, value: object) -> Html:
        """
        Overload function for - and -= operators
        :type  value: object
        :param value: object to be removed

        :rtype:       object reference
        :returns:     reference to object with value removed
        """
        del self[self.index(value)]
        return self

    #
    __isub__ = __sub__

    def remove(self, value: object) -> Any:
        """Preserve the legacy chainable result, unlike list.remove's None."""
        return self.__sub__(value)

    #
    def __str__(self) -> str:
        """Render the document without recursively formatting child lists."""
        return "".join(map(str, self))

    def _walk(self, indent: str | None, tabs: str) -> Iterator[tuple[str, object]]:
        """Walk snapshots in document order; only an active ancestor is a cycle."""
        active: set[int] = set()
        stack: list[tuple[Html, Iterator[object], str, int]] = []

        def descend(node: Html, base: str, depth: int) -> None:
            """Apply the node's own indentation and snapshot its immediate children."""
            if id(node) in active:
                raise ValueError(_("An HTML report element contains itself."))
            active.add(id(node))
            if indent is not None:
                if node.indent is None:
                    base, depth = "", 0
                elif node.indent:
                    depth += 1
                if node.inline:
                    stack.append((node, iter((str(node),)), base, depth))
                    return
            stack.append((node, iter(node[:]), base, depth))

        descend(self, tabs, 0)
        while stack:
            node, children, base, depth = stack[-1]
            try:
                child = next(children)
            except StopIteration:
                active.remove(id(node))
                stack.pop()
                continue
            if isinstance(child, Html):
                descend(child, base, depth)
            else:
                prefix = base + indent * depth if indent else base
                yield prefix, child

    def __iter__(self) -> Iterator[Any]:
        """Yield each original leaf, including repeated shared subtrees."""
        for _prefix, item in self._walk(None, ""):
            yield item

    #
    iterkeys = itervalues = iteritems = __iter__

    #
    def write(
        self,
        method: Callable[[str], object] = print,
        indent: str = "\t",
        tabs: str = "",
    ) -> None:
        """
        Output function: performs an insertion-order tree traversal and
                         calls supplied method for each item found.

        :type  method:   function reference
        :param method:   function to call with each item found
        :type  indent:   string
        :param indenf:   string to use for indentation. Default = '\t' (tab)
        :type  tabs:     string
        :param tabs:     starting indentation
        """
        for prefix, item in self._walk(indent, tabs):
            method(prefix + str(item))

    #
    def addXML(
        self,
        version: float | str = 1.0,
        encoding: str = "UTF-8",
        standalone: str = "no",
    ) -> None:
        """
        Add an XML statement to the start of the list for this object

        :type  version:    decimal number
        :param version:    version of XML to be used. Defaults to 1.0
        :type  encoding:   string
        :param encoding:   encoding method to be used. Defaults to "UTF-8"
        :type  standalone: string
        :param standalone: "yes" or "no".  Defaults to "no"
        """
        xmldecl = Html.xmldecl(
            version=version, encoding=encoding, standalone=standalone
        )
        self[0:0] = [xmldecl]

    #
    def addDOCTYPE(
        self,
        name: str = "html",
        public: str = "PUBLIC",
        external_id: str = _HTML5,
        *args: object,
    ) -> None:
        """
        Add a DOCTYPE statement to the start of the list

        :type  name:        string
        :param name:        name of this DOCTYPE. Defaults to "html"
        :type  external_id: string
        :param external_id: external identifier of this DOCTYPE.
                            Defaults to XHTML 1.0 STRICT
        :type  args:        object
        :param args:        0 or more positional parameters to be added
                            to this DOCTYPE.
        """
        doctype = (
            "<!DOCTYPE %s %s %s%s"
            % (
                name,
                ("" if external_id == _HTML5 else public),
                external_id,
                " %s" * len(args) % args,
            )
        ).rstrip() + ">"
        # Note: DOCTYPE declaration must follow XML declaration

        # if len(self) and self[0][:6] == '<?xml ':
        if self[0][:6] == "<?xml ":
            self[1:1] = [doctype]
        else:
            self[0:0] = [doctype]

    #
    @property
    def tag(self) -> str:
        """
        The HTML tag for this object.

        :rtype:   string
        :returns: HTML tag
        """
        return str(self[0]).split()[0].strip("< >")

    #
    @tag.setter
    def tag(self, newtag: str) -> None:
        """Rename a paired or self-closing element."""
        curtag = self.tag

        # Replace closing tag, if any

        if self[-1] == "</%s>" % curtag:
            self[-1] = "</%s>" % newtag

        # Replace opening tag

        self[0] = self[0].replace("<" + curtag, "<" + newtag)

    #
    @property
    def attr(self) -> str:
        """
        The HTML attributes for this object.

        :rtype:   string
        :returns: HTML attributes
        """
        attr = str(self[0]).strip("<!?/>").split(None, 1)
        return attr[1] if len(attr) > 1 else ""

    #
    @attr.setter
    def attr(self, value: str) -> None:
        """Replace the opening element's attribute text."""
        beg = len(self.tag) + 1

        # See if self-closed or normal

        end = -2 if self.close is False else -1
        self[0] = self[0][:beg] + " " + value + self[0][end:]

    #
    @attr.deleter
    def attr(self) -> None:
        """Remove attributes while preserving the closing delimiter."""
        self[0] = (
            "<"
            + self.tag
            + (  # Set correct closing delimiter(s)
                " />" if self.close is False else ">"
            )
        )

    #
    @property
    def inside(self) -> list[Any]:
        """
        The list of items between opening and closing tags.

        :rtype:   list
        :returns: list of items between opening and closing HTML tags
        """
        return self[1:-1]

    #
    @inside.setter
    def inside(self, value: object) -> None:
        """Replace only the contents between the existing tags."""
        if len(self) < 2:
            raise AttributeError("No closing tag. Cannot set inside value")
        if (
            isinstance(value, Html)
            or not hasattr(value, "__iter__")
            or isinstance(value, str)
        ):
            value = [value]
        self[1:-1] = value

    #
    @inside.deleter
    def inside(self) -> None:
        """Clear content without changing the outer tags."""
        if len(self) > 2:
            self[:] = self[:1] + self[-1:]

    #
    def __enter__(self) -> Html:
        """Expose this element to a report context manager."""
        return self

    #
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool:
        """Let rendering exceptions propagate to the report writer."""
        return exc_type is None


# ------------------------------------------------------------------------
#
# Functions
#
# ------------------------------------------------------------------------
def xml_lang() -> str:
    """Return the active locale's language tag for an HTML report."""
    return glocale.lang[:5].replace("_", "-")
