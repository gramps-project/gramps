#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2000-2007  Donald N. Allingham
# Copyright (C) 2002       Gary Shao
# Copyright (C) 2007       Brian G. Matherly
# Copyright (C) 2009       Benny Malengier
# Copyright (C) 2009       Gary Burton
# Copyright (C) 2014       Nick Hall
# Copyright (C) 2017       Paul Franklin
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

# -------------------------------------------------------------------------
#
# standard python modules
#
# -------------------------------------------------------------------------
import copy
import hashlib
import os
import tempfile
from io import BytesIO, StringIO
from xml.sax.saxutils import escape
from xml.sax.xmlreader import AttributesImpl


def escxml(string: str) -> str:
    """
    Escapes XML special characters.
    """
    if any(
        char not in "\t\n\r"
        and not (
            0x20 <= ord(char) <= 0xD7FF
            or 0xE000 <= ord(char) <= 0xFFFD
            or 0x10000 <= ord(char) <= 0x10FFFF
        )
        for char in string
    ):
        raise ValueError(_("A stylesheet contains a character XML cannot store."))
    return escape(string, {'"': "&quot;", "\n": "&#10;", "\r": "&#13;", "\t": "&#9;"})


# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from .paragraphstyle import ParagraphStyle
from .fontstyle import FontStyle
from .tablestyle import TableStyle, TableCellStyle
from .graphicstyle import GraphicsStyle
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.utils.file import settings_parser
from gramps.gen.utils.configmanager import (
    preserve_config_permissions,
    replace_config_file,
)

_ = glocale.translation.gettext

# -------------------------------------------------------------------------
#
# set up logging
#
# -------------------------------------------------------------------------
import logging

log = logging.getLogger(".stylesheet")

# -------------------------------------------------------------------------
#
# SAX interface
#
# -------------------------------------------------------------------------
from xml.sax import handler


# ------------------------------------------------------------------------
#
# cnv2color
#
# ------------------------------------------------------------------------
def cnv2color(text):
    """
    converts a hex value in the form of #XXXXXX into a tuple of integers
    representing the RGB values
    """
    return (int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))


# ------------------------------------------------------------------------
#
# StyleSheetList
#
# ------------------------------------------------------------------------
class StyleSheetList:
    """
    Interface into the user's defined style sheets. Each StyleSheetList
    has a predefined default style specified by the report. Additional
    styles are loaded from a specified XML file if it exists.
    """

    def __init__(self, filename: str, defstyle: "StyleSheet") -> None:
        """
        Create a new StyleSheetList from the specified default style and
        any other styles that may be defined in the specified file.

        file - XML file that contains style definitions
        defstyle - default style
        """
        defstyle.set_name("default")
        self.map = {"default": defstyle}
        self.__file = filename
        self._load_error: str | None = None
        self._file_signature: tuple[str, bytes | None] | None = None
        self.parse()

    def get_load_error(self) -> str | None:
        """Return the last complete-read error without exposing partial styles."""
        return self._load_error

    def create_draft(self) -> "StyleSheetList":
        """Return detached styles and the file identity captured when loaded."""
        return copy.deepcopy(self)

    def apply_draft(self, draft: "StyleSheetList") -> None:
        """Persist a detached draft before publishing it to existing readers."""
        if draft.__file != self.__file:
            raise ValueError(_("This stylesheet draft belongs to another file."))
        published = copy.deepcopy(draft.map)
        draft.save()
        self.map.clear()
        self.map.update(published)
        self._file_signature = draft._file_signature
        self._load_error = None

    def delete_style_sheet(self, name: str) -> None:
        """
        Remove a style from the list. Since each style must have a
        unique name, the name is used to delete the stylesheet.

        name - Name of the style to delete
        """
        del self.map[name]

    def get_style_sheet_map(self) -> dict[str, "StyleSheet"]:
        """
        Return the map of names to styles.
        """
        return self.map

    def get_style_sheet(self, name: str) -> "StyleSheet":
        """
        Return the StyleSheet associated with the name

        name - name associated with the desired StyleSheet.
        """
        return self.map[name]

    def get_style_names(self) -> list[str]:
        "Return a list of all the style names in the StyleSheetList"
        return list(self.map.keys())

    def set_style_sheet(self, name: str, style: "StyleSheet") -> None:
        """
        Add or replaces a StyleSheet in the StyleSheetList. The
        default style may not be replaced.

        name - name associated with the StyleSheet to add or replace.
        style - definition of the StyleSheet
        """
        style.set_name(name)
        if name != "default":
            self.map[name] = style

    def save(self) -> None:
        """Replace a complete UTF-8 stylesheet, preserving the previous file on failure."""
        if self._load_error is not None:
            raise OSError(
                _(
                    "Saved styles could not be read. Restore or repair the file before saving."
                )
            )
        target, signature = self._read_file_signature()
        if (target, signature) != self._file_signature:
            raise OSError(
                _(
                    "The saved stylesheet has changed. Reopen the report to read the current styles before saving."
                )
            )
        if signature is not None:
            self._check_target_permissions(target)
        output = StringIO()
        self.write(output)
        content = output.getvalue().encode("utf-8")
        temporary = None
        try:
            descriptor, temporary = tempfile.mkstemp(
                prefix=".gramps-style-", suffix=".tmp", dir=os.path.dirname(target)
            )
            with os.fdopen(descriptor, "wb") as staged:
                preserve_config_permissions(temporary, target)
                staged.write(content)
                staged.flush()
                os.fsync(staged.fileno())
            if self._read_file_signature() != self._file_signature:
                raise OSError(
                    _(
                        "The saved stylesheet changed while saving. The draft is still available."
                    )
                )
            if signature is not None:
                self._check_target_permissions(target)
            replace_config_file(temporary, target)
            temporary = None
            self._file_signature = (target, hashlib.sha256(content).digest())
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    log.warning("Could not remove staged stylesheet %s", temporary)

    def _check_target_permissions(self, target: str) -> None:
        """Retain direct-write permission and hard-link safeguards before replacement."""
        metadata = os.stat(target)
        if not os.access(target, os.W_OK) or not metadata.st_mode & 0o222:
            raise PermissionError(_("The saved stylesheet is read-only."))
        if metadata.st_nlink > 1:
            raise OSError(
                _(
                    "The saved stylesheet has hard links. Use a separate copy before editing it."
                )
            )

    def _read_file_signature(self) -> tuple[str, bytes | None]:
        """Identify the resolved file by its exact contents, including absence."""
        target = os.path.realpath(os.path.abspath(self.__file))
        try:
            with open(target, "rb") as source:
                signature = hashlib.sha256(source.read()).digest()
        except FileNotFoundError:
            signature = None
        return target, signature

    def write(self, xml_file: StringIO) -> None:
        """Serialise every native style using the existing format and writer hooks."""
        xml_file.write('<?xml version="1.0" encoding="utf-8"?>\n')
        xml_file.write("<stylelist>\n")
        for name in sorted(self.map):
            if name == "default":
                continue
            sheet = self.map[name]
            xml_file.write('  <sheet name="%s">\n' % escxml(name))
            for p_name in sorted(sheet.get_paragraph_style_names()):
                self.write_paragraph_style(xml_file, sheet, p_name)
            for t_name in sorted(sheet.get_table_style_names()):
                self.write_table_style(xml_file, sheet, t_name)
            for c_name in sorted(sheet.get_cell_style_names()):
                self.write_cell_style(xml_file, sheet, c_name)
            for g_name in sorted(sheet.get_draw_style_names()):
                self.write_graphics_style(xml_file, sheet, g_name)
            xml_file.write("  </sheet>\n")
        xml_file.write("</stylelist>\n")

    def write_paragraph_style(self, xml_file, sheet, p_name):
        para = sheet.get_paragraph_style(p_name)

        # Get variables for substitutions
        font = para.get_font()
        rmargin = float(para.get_right_margin())
        lmargin = float(para.get_left_margin())
        findent = float(para.get_first_indent())
        tmargin = float(para.get_top_margin())
        bmargin = float(para.get_bottom_margin())
        padding = float(para.get_padding())
        bg_color = para.get_background_color()

        # Write out style definition
        xml_file.write(
            '    <style name="%s">\n' % escxml(p_name)
            + "      <font "
            + 'face="%d" ' % font.get_type_face()
            + 'size="%d" ' % font.get_size()
            + 'italic="%d" ' % font.get_italic()
            + 'bold="%d" ' % font.get_bold()
            + 'underline="%d" ' % font.get_underline()
            + 'color="#%02x%02x%02x" ' % font.get_color()
            + "/>\n"
            + "      <para "
            + 'description="%s" ' % escxml(para.get_description())
            + 'rmargin="%.3f" ' % rmargin
            + 'lmargin="%.3f" ' % lmargin
            + 'first="%.3f" ' % findent
            + 'tmargin="%.3f" ' % tmargin
            + 'bmargin="%.3f" ' % bmargin
            + 'pad="%.3f" ' % padding
            + 'bgcolor="#%02x%02x%02x" ' % bg_color
            + 'level="%d" ' % para.get_header_level()
            + 'align="%d" ' % para.get_alignment()
            + 'tborder="%d" ' % para.get_top_border()
            + 'lborder="%d" ' % para.get_left_border()
            + 'rborder="%d" ' % para.get_right_border()
            + 'bborder="%d" ' % para.get_bottom_border()
            + "/>\n"
            + "    </style>\n"
        )

    def write_table_style(self, xml_file, sheet, t_name):
        t_style = sheet.get_table_style(t_name)

        # Write out style definition
        xml_file.write(
            '    <style name="%s">\n' % escxml(t_name)
            + "      <table "
            + 'description="%s" ' % escxml(t_style.get_description())
            + 'width="%d" ' % t_style.get_width()
            + 'columns="%d"' % t_style.get_columns()
            + ">\n"
        )

        for col in range(t_style.get_columns()):
            column_width = t_style.get_column_width(col)
            xml_file.write('        <column width="%d" />\n' % column_width)

        xml_file.write("      </table>\n")
        xml_file.write("    </style>\n")

    def write_cell_style(self, xml_file, sheet, c_name):
        cell = sheet.get_cell_style(c_name)

        # Write out style definition
        xml_file.write(
            '    <style name="%s">\n' % escxml(c_name)
            + "      <cell "
            + 'description="%s" ' % escxml(cell.get_description())
            + 'lborder="%d" ' % cell.get_left_border()
            + 'rborder="%d" ' % cell.get_right_border()
            + 'tborder="%d" ' % cell.get_top_border()
            + 'bborder="%d" ' % cell.get_bottom_border()
            + 'pad="%.3f" ' % cell.get_padding()
            + "/>\n"
            + "    </style>\n"
        )

    def write_graphics_style(self, xml_file, sheet, g_name):
        draw = sheet.get_draw_style(g_name)

        # Write out style definition
        xml_file.write(
            '    <style name="%s">\n' % escxml(g_name)
            + "      <draw "
            + 'description="%s" ' % escxml(draw.get_description())
            + 'para="%s" ' % escxml(draw.get_paragraph_style())
            + 'width="%.3f" ' % draw.get_line_width()
            + 'style="%d" ' % draw.get_line_style()
            + 'color="#%02x%02x%02x" ' % draw.get_color()
            + 'fillcolor="#%02x%02x%02x" ' % draw.get_fill_color()
            + 'shadow="%d" ' % draw.get_shadow()
            + 'space="%.3f" ' % draw.get_shadow_space()
            + "/>\n"
            + "    </style>\n"
        )

    def parse(self) -> None:
        """Publish only completely parsed files and retain a recoverable read error."""
        try:
            target = os.path.realpath(os.path.abspath(self.__file))
            try:
                with open(target, "rb") as source:
                    content = source.read()
            except FileNotFoundError:
                self._file_signature = (target, None)
                self._load_error = None
                return
            staged = self.create_draft()
            parser = settings_parser()
            reader = SheetParser(staged)
            parser.setContentHandler(reader)
            parser.parse(BytesIO(content))
            if not reader.complete:
                raise ValueError(
                    _("The stylesheet does not contain a complete style list.")
                )
            self.map.clear()
            self.map.update(staged.map)
            self._file_signature = (target, hashlib.sha256(content).digest())
            self._load_error = None
        except Exception as error:
            self._load_error = str(error)
            log.warning("Could not read stylesheet (%s)", type(error).__name__)


# ------------------------------------------------------------------------
#
# StyleSheet
#
# ------------------------------------------------------------------------
class StyleSheet:
    """
    A collection of named paragraph styles.
    """

    def __init__(self, obj: "StyleSheet | None" = None) -> None:
        """
        Create a new empty StyleSheet.

        :param obj: if not None, creates the StyleSheet from the values in
                    obj, instead of creating an empty StyleSheet
        """
        self.para_styles: dict[str, ParagraphStyle] = {}
        self.draw_styles: dict[str, GraphicsStyle] = {}
        self.table_styles: dict[str, TableStyle] = {}
        self.cell_styles: dict[str, TableCellStyle] = {}
        self.name = ""
        if obj is not None:
            for style_name, paragraph in obj.para_styles.items():
                self.para_styles[style_name] = ParagraphStyle(paragraph)
            for style_name, drawing in obj.draw_styles.items():
                self.draw_styles[style_name] = GraphicsStyle(drawing)
            for style_name, table in obj.table_styles.items():
                self.table_styles[style_name] = TableStyle(table)
            for style_name, cell in obj.cell_styles.items():
                self.cell_styles[style_name] = TableCellStyle(cell)

    def set_name(self, name: str) -> None:
        """
        Set the name of the StyleSheet

        :param name: The name to be given to the StyleSheet
        """
        self.name = name

    def get_name(self) -> str:
        """
        Return the name of the StyleSheet
        """
        return self.name

    def clear(self) -> None:
        "Remove all styles from the StyleSheet"
        self.para_styles = {}
        self.draw_styles = {}
        self.table_styles = {}
        self.cell_styles = {}

    def is_empty(self) -> bool:
        "Checks if any styles are defined"
        return not (
            self.para_styles
            or self.draw_styles
            or self.table_styles
            or self.cell_styles
        )

    def add_paragraph_style(self, name: str, style: ParagraphStyle) -> None:
        """
        Add a paragraph style to the style sheet.

        :param name: The name of the :class:`.ParagraphStyle`
        :param style: :class:`.ParagraphStyle` instance to be added.
        """
        self.para_styles[name] = ParagraphStyle(style)

    def get_paragraph_style(self, name: str) -> ParagraphStyle:
        """
        Return the :class:`.ParagraphStyle` associated with the name

        :param name: name of the :class:`.ParagraphStyle` that is wanted
        """
        return ParagraphStyle(self.para_styles[name])

    def get_paragraph_style_names(self) -> list[str]:
        "Return the list of paragraph names in the StyleSheet"
        return list(self.para_styles.keys())

    def add_draw_style(self, name: str, style: GraphicsStyle) -> None:
        """
        Add a draw style to the style sheet.

        :param name: The name of the :class:`.GraphicsStyle`
        :param style: :class:`.GraphicsStyle` instance to be added.
        """
        self.draw_styles[name] = GraphicsStyle(style)

    def get_draw_style(self, name: str) -> GraphicsStyle:
        """
        Return the :class:`.GraphicsStyle` associated with the name

        :param name: name of the :class:`.GraphicsStyle` that is wanted
        """
        return GraphicsStyle(self.draw_styles[name])

    def get_draw_style_names(self) -> list[str]:
        "Return the list of draw style names in the StyleSheet"
        return list(self.draw_styles.keys())

    def add_table_style(self, name: str, style: TableStyle) -> None:
        """
        Add a table style to the style sheet.

        :param name: The name of the :class:`.TableStyle`
        :param style: :class:`.TableStyle` instance to be added.
        """
        self.table_styles[name] = TableStyle(style)

    def get_table_style(self, name: str) -> TableStyle:
        """
        Return the :class:`.TableStyle` associated with the name

        :param name: name of the :class:`.TableStyle` that is wanted
        """
        return TableStyle(self.table_styles[name])

    def get_table_style_names(self) -> list[str]:
        "Return the list of table style names in the StyleSheet"
        return list(self.table_styles.keys())

    def add_cell_style(self, name: str, style: TableCellStyle) -> None:
        """
        Add a cell style to the style sheet.

        :param name: The name of the :class:`.TableCellStyle`
        :param style: :class:`.TableCellStyle` instance to be added.
        """
        self.cell_styles[name] = TableCellStyle(style)

    def get_cell_style(self, name: str) -> TableCellStyle:
        """
        Return the :class:`.TableCellStyle` associated with the name

        :param name: name of the :class:`.TableCellStyle` that is wanted
        """
        return TableCellStyle(self.cell_styles[name])

    def get_cell_style_names(self) -> list[str]:
        "Return the list of cell style names in the StyleSheet"
        return list(self.cell_styles.keys())


# -------------------------------------------------------------------------
#
# SheetParser
#
# -------------------------------------------------------------------------
class SheetParser(handler.ContentHandler):
    """
    SAX parsing class for the StyleSheetList XML file.
    """

    def __init__(self, sheetlist):
        """
        Create a SheetParser class that populates the passed StyleSheetList
        class.

        sheetlist - :class:`StyleSheetList` instance to be loaded from the file.
        """
        handler.ContentHandler.__init__(self)
        self.sheetlist = sheetlist
        self.f = None
        self.p = None
        self.s = None
        self.t = None
        self.column_widths = []
        self.sheet_name = None
        self.style_name = None
        self.stack = []
        self.complete = False
        self.seen_sheets = set()

    def startElement(self, tag: str, attrs: AttributesImpl) -> None:
        """
        Overridden class that handles the start of a XML element
        """
        parent = self.stack[-1] if self.stack else None
        allowed = {
            None: ("stylelist",),
            "stylelist": ("sheet",),
            "sheet": ("style",),
            "style": ("font", "para", "table", "cell", "draw"),
            "table": ("column",),
        }
        if self.complete or tag not in allowed.get(parent, ()):
            raise ValueError(
                _("The stylesheet contains an unexpected element: %s") % tag
            )
        self.stack.append(tag)
        if tag == "sheet":
            self.s = StyleSheet(self.sheetlist.map["default"])
            self.sheet_name = attrs["name"]
            if self.sheet_name in self.seen_sheets:
                raise ValueError(
                    _("The stylesheet contains a repeated sheet name: %s")
                    % self.sheet_name
                )
            self.seen_sheets.add(self.sheet_name)
        elif tag == "font":
            self.f = FontStyle()
            self.f.set_type_face(int(attrs["face"]))
            self.f.set_size(int(attrs["size"]))
            self.f.set_italic(int(attrs["italic"]))
            self.f.set_bold(int(attrs["bold"]))
            self.f.set_underline(int(attrs["underline"]))
            self.f.set_color(cnv2color(attrs["color"]))
        elif tag == "para":
            self.p = ParagraphStyle()
            if "description" in attrs:
                self.p.set_description(attrs["description"])
            self.p.set_right_margin(float(attrs["rmargin"]))
            self.p.set_left_margin(float(attrs["lmargin"]))
            self.p.set_first_indent(float(attrs["first"]))
            try:
                # This is needed to read older style files
                # lacking tmargin and bmargin
                self.p.set_top_margin(float(attrs["tmargin"]))
                self.p.set_bottom_margin(float(attrs["bmargin"]))
            except KeyError:
                pass
            self.p.set_padding(float(attrs["pad"]))
            self.p.set_alignment(int(attrs["align"]))
            self.p.set_right_border(int(attrs["rborder"]))
            self.p.set_header_level(int(attrs["level"]))
            self.p.set_left_border(int(attrs["lborder"]))
            self.p.set_top_border(int(attrs["tborder"]))
            self.p.set_bottom_border(int(attrs["bborder"]))
            self.p.set_background_color(cnv2color(attrs["bgcolor"]))
            self.p.set_font(self.f)
        elif tag == "style":
            self.style_name = attrs["name"]
            self.f = FontStyle()
        elif tag == "table":
            self.t = TableStyle()
            if "description" in attrs:
                self.t.set_description(attrs["description"])
            self.t.set_width(int(attrs["width"]))
            self.t.set_columns(int(attrs["columns"]))
            self.column_widths = []
        elif tag == "column":
            self.column_widths.append(int(attrs["width"]))
        elif tag == "cell":
            self.c = TableCellStyle()
            if "description" in attrs:
                self.c.set_description(attrs["description"])
            self.c.set_left_border(int(attrs["lborder"]))
            self.c.set_right_border(int(attrs["rborder"]))
            self.c.set_top_border(int(attrs["tborder"]))
            self.c.set_bottom_border(int(attrs["bborder"]))
            self.c.set_padding(float(attrs["pad"]))
        elif tag == "draw":
            self.g = GraphicsStyle()
            if "description" in attrs:
                self.g.set_description(attrs["description"])
            self.g.set_paragraph_style(attrs["para"])
            self.g.set_line_width(float(attrs["width"]))
            self.g.set_line_style(int(attrs["style"]))
            self.g.set_color(cnv2color(attrs["color"]))
            self.g.set_fill_color(cnv2color(attrs["fillcolor"]))
            self.g.set_shadow(int(attrs["shadow"]), float(attrs["space"]))

    def endElement(self, tag: str) -> None:
        "Overridden class that handles the end of a XML element"
        self.stack.pop()
        if tag == "stylelist":
            self.complete = True
        elif tag == "sheet":
            self.sheetlist.set_style_sheet(self.sheet_name, self.s)
        elif tag == "para":
            self.s.add_paragraph_style(self.style_name, self.p)
        elif tag == "table":
            if len(self.column_widths) != self.t.get_columns():
                raise ValueError(
                    _("The stylesheet table has an incomplete column list.")
                )
            self.t.set_column_widths(self.column_widths)
            self.s.add_table_style(self.style_name, self.t)
        elif tag == "cell":
            self.s.add_cell_style(self.style_name, self.c)
        elif tag == "draw":
            self.s.add_draw_style(self.style_name, self.g)
