#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2026  Gramps developers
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

"""Reports/Text Reports/Research Brief Report.

Renders the local research plan for one person through the standard
report formats.  The plan is computed from recorded values only;
suggestions are leads to investigate, never identity decisions.  The
privacy-checked (shareable) form is the default so a generated file
does not quietly carry a living or private person's details.
"""

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale

_ = glocale.translation.gettext
from gramps.gen.display.name import displayer as _nd
from gramps.gen.errors import ReportError
from gramps.gen.plug.docgen import (
    FONT_SANS_SERIF,
    INDEX_TYPE_TOC,
    IndexMark,
    FontStyle,
    ParagraphStyle,
    PARA_ALIGN_CENTER,
)
from gramps.gen.plug.menu import BooleanOption, PersonOption
from gramps.gen.plug.report import MenuReportOptions, Report, stdoptions, utils
from gramps.gen.utils.researchplan import build_research_plan, render_research_brief


# ------------------------------------------------------------------------
#
# ResearchBriefReport
#
# ------------------------------------------------------------------------
class ResearchBriefReport(Report):
    """Write one person's local research brief as a text report."""

    def __init__(self, database, options, user):
        """Resolve the centre person and brief privacy choices."""
        Report.__init__(self, database, options, user)
        menu = options.menu
        self.set_locale(menu.get_option_by_name("trans").get_value())
        stdoptions.run_date_format_option(self, menu)
        stdoptions.run_name_format_option(self, menu)
        pid = menu.get_option_by_name("pid").get_value()
        self.center_person = self.database.get_person_from_gramps_id(pid)
        if self.center_person is None:
            raise ReportError(_("Person %s is not in the Database") % pid)
        self.shareable = menu.get_option_by_name("shareable").get_value()
        self.include_living = menu.get_option_by_name("incl_living").get_value()

    def write_report(self):
        """Write the rendered brief, one paragraph per brief line."""
        plan = build_research_plan(self.database, self.center_person.handle)
        if plan is None:
            raise ReportError(_("A research plan could not be built for this person."))
        brief = render_research_brief(
            plan, shareable=self.shareable, include_living=self.include_living
        )
        title = self._("Research Brief Report")
        self.doc.start_paragraph("RB-Title")
        self.doc.write_text(title, IndexMark(title, INDEX_TYPE_TOC, 1))
        self.doc.end_paragraph()
        for line in brief.splitlines():
            if not line:
                continue
            style = (
                "RB-Heading"
                if line.endswith(":") and not line.startswith("-")
                else "RB-Normal"
            )
            self.doc.start_paragraph(style)
            self.doc.write_text(line)
            self.doc.end_paragraph()


# ------------------------------------------------------------------------
#
# ResearchBriefOptions
#
# ------------------------------------------------------------------------
class ResearchBriefOptions(MenuReportOptions):
    """Defines options and provides handling interface."""

    def __init__(self, name, dbase):
        self.__db = dbase
        self.__pid = None
        MenuReportOptions.__init__(self, name, dbase)

    def get_subject(self):
        """Return a string that describes the subject of the report."""
        if self.__pid is None:
            return _("Research Brief Report")
        gid = self.__pid.get_value()
        person = self.__db.get_person_from_gramps_id(gid)
        return _nd.display(person) if person else _("Research Brief Report")

    def add_menu_options(self, menu):
        """Add centre-person and brief-privacy options."""
        category_name = _("Report Options")

        self.__pid = PersonOption(_("Center Person"))
        self.__pid.set_help(_("The center person for the report"))
        menu.add_option(category_name, "pid", self.__pid)

        shareable = BooleanOption(_("Privacy-checked (shareable) brief"), True)
        shareable.set_help(
            _(
                "Withhold a living or private person's recorded details "
                "so the generated file can be shared more safely."
            )
        )
        menu.add_option(category_name, "shareable", shareable)

        incl_living = BooleanOption(
            _("Include living or private details in a shareable brief"), False
        )
        incl_living.set_help(
            _(
                "Only enable this for people whose recorded details you "
                "have permission to share."
            )
        )
        menu.add_option(category_name, "incl_living", incl_living)

        stdoptions.add_name_format_option(menu, category_name)
        locale_opt = stdoptions.add_localization_option(menu, category_name)
        stdoptions.add_date_format_option(menu, category_name, locale_opt)

    def make_default_style(self, default_style):
        """Make the default output style for the Research Brief Report."""
        font = FontStyle()
        font.set_size(16)
        font.set_type_face(FONT_SANS_SERIF)
        font.set_bold(1)
        para = ParagraphStyle()
        para.set_header_level(1)
        para.set_bottom_border(1)
        para.set_bottom_margin(utils.pt2cm(8))
        para.set_font(font)
        para.set_alignment(PARA_ALIGN_CENTER)
        para.set_description(_("The style used for the title."))
        default_style.add_paragraph_style("RB-Title", para)

        font = FontStyle()
        font.set(face=FONT_SANS_SERIF, size=12, bold=1)
        para = ParagraphStyle()
        para.set_font(font)
        para.set_top_margin(utils.pt2cm(8))
        para.set_bottom_margin(utils.pt2cm(4))
        para.set_description(_("The style used for brief section headings."))
        default_style.add_paragraph_style("RB-Heading", para)

        font = FontStyle()
        font.set_size(10)
        para = ParagraphStyle()
        para.set_font(font)
        para.set_top_margin(utils.pt2cm(3))
        para.set_bottom_margin(utils.pt2cm(3))
        para.set_description(_("The basic style used for the text display."))
        default_style.add_paragraph_style("RB-Normal", para)
