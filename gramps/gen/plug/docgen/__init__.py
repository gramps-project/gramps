#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2009 B. Malengier
# Copyright (C) 2010       Jakim Friant
# Copyright (C) 2011       Adam Stein <adam@csh.rit.edu>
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
The docgen package providing the API the document generating plugins can use.
A docgen plugin should fully implement this api for TextDoc or DrawDoc
"""

from .basedoc import BaseDoc as BaseDoc
from .paperstyle import (
    PaperSize as PaperSize,
    PaperStyle as PaperStyle,
    PAPER_PORTRAIT as PAPER_PORTRAIT,
    PAPER_LANDSCAPE as PAPER_LANDSCAPE,
)
from .fontstyle import (
    FontStyle as FontStyle,
    FONT_SANS_SERIF as FONT_SANS_SERIF,
    FONT_SERIF as FONT_SERIF,
    FONT_MONOSPACE as FONT_MONOSPACE,
)
from .paragraphstyle import (
    ParagraphStyle as ParagraphStyle,
    PARA_ALIGN_CENTER as PARA_ALIGN_CENTER,
    PARA_ALIGN_LEFT as PARA_ALIGN_LEFT,
    PARA_ALIGN_RIGHT as PARA_ALIGN_RIGHT,
    PARA_ALIGN_JUSTIFY as PARA_ALIGN_JUSTIFY,
)
from .tablestyle import TableStyle as TableStyle, TableCellStyle as TableCellStyle
from .stylesheet import (
    StyleSheetList as StyleSheetList,
    StyleSheet as StyleSheet,
    SheetParser,
)
from .graphicstyle import (
    GraphicsStyle as GraphicsStyle,
    SOLID as SOLID,
    DASHED as DASHED,
    DOTTED,
)
from .textdoc import (
    TextDoc as TextDoc,
    IndexMark as IndexMark,
    INDEX_TYPE_ALP as INDEX_TYPE_ALP,
    INDEX_TYPE_TOC as INDEX_TYPE_TOC,
    URL_PATTERN as URL_PATTERN,
    LOCAL_HYPERLINK as LOCAL_HYPERLINK,
    LOCAL_TARGET as LOCAL_TARGET,
)
from .drawdoc import DrawDoc as DrawDoc
from .graphdoc import GVDoc
from .treedoc import TreeDoc
