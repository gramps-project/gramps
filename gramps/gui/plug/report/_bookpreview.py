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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
"""One detached native page preview for an entire ordered book composition."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from copy import deepcopy
from hashlib import sha256
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.errors import ValidationError
from gramps.gen.plug.docgen import PaperSize, PaperStyle, StyleSheet
from gramps.gen.plug.report import append_styles
from gramps.gen.plug.report._options import OptionHandler
from gramps.gen.proxy import CacheProxyDb
from ._presets import (
    class_name,
    encode_value,
    filter_registry,
    menu_snapshot,
    report_callback_errors,
    tree_identity,
)
from ._preview import (
    PreviewDocument,
    PreviewUser,
    ReportPreview,
    attach_preview,
    prepare_preview_report,
    preserve_date_displayers,
    preserve_relationship_calculator,
    require_supported_relationship_calculator,
    supported_renderer,
    supported_report,
)

_ = glocale.translation.gettext
MAX_BOOK_PREVIEW_SECTIONS = 32
MAX_BOOK_PREVIEW_WORK = 800000


def section_supported(item: Any) -> bool:
    """Require the same reviewed native report and option implementation as single previews."""
    return supported_report(
        SimpleNamespace(raw_name=item.get_name(), options=item.option_class),
        item.get_write_item(),
    )


def style_identity(item: Any) -> tuple[str, str, str | None]:
    """Identify selected saved styles without mutating the live section handler."""
    path = Path(item.option_class.handler.get_stylesheet_savefile())
    try:
        digest = sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        digest = None
    return item.get_style_name(), str(path), digest


def capture_book(dialog: Any) -> dict[str, Any]:
    """Read ordered sections, exact typed options, styles and global document controls."""
    if dialog.dbstate.db is not dialog.db or not dialog.db.is_open():
        raise ValidationError(_("The original family tree is no longer open."))
    plugin = dialog.format_menu.get_active_plugin()
    paper = dialog.paper_frame
    dimensions = [
        float(getattr(paper, key).get_text().replace(",", "."))
        * paper.paper_unit_multiplier
        for key in ("pwidth", "pheight", "lmargin", "rmargin", "tmargin", "bmargin")
    ]
    if not all(math.isfinite(value) and value >= 0 for value in dimensions) or not all(
        value > 0 for value in dimensions[:2]
    ):
        raise ValidationError(_("Enter valid book paper dimensions and margins."))
    sections = []
    for item in dialog.book.get_item_list():
        options = item.option_class
        sections.append(
            {
                "id": item.get_name(),
                "name": item.get_translated_name(),
                "report": class_name(item.get_write_item()),
                "class": class_name(options),
                "options": menu_snapshot(options, dialog.db),
                "handler_values": deepcopy(options.handler.options_dict),
                "style": style_identity(item),
            }
        )
    snapshot = {
        "tree": tree_identity(dialog.db),
        "name": dialog.book.get_name(),
        "sections": sections,
        "filter_registry": filter_registry(dialog.db),
        "format": (
            plugin.get_basedocname(),
            class_name(plugin.get_basedoc()),
            plugin.get_extension(),
        ),
        "document_options": menu_snapshot(
            getattr(dialog, "doc_options", None), dialog.db
        ),
        "paper": (
            paper.metric.get_active(),
            paper.papersize_menu.get_value()[1],
            paper.orientation_menu.get_value(),
            dimensions,
        ),
        "destination": dialog.target_fileentry.get_full_path(0),
        "viewer": dialog.open_with_app.get_active(),
    }
    encode_value(snapshot)
    return snapshot


def require_book_work_limit(document: PreviewDocument) -> None:
    """Bound aggregate recorded elements and text without truncating any section."""
    pending = [document._doc]
    work = 0
    while pending:
        element = pending.pop()
        work += 1 + len(getattr(element, "_text", ""))
        if work > MAX_BOOK_PREVIEW_WORK:
            raise ValidationError(
                _(
                    "This complete book exceeds the interactive preview limit. "
                    "Generate it normally or preview a smaller book composition. No partial preview is shown."
                )
            )
        pending.extend(element.get_children())


def record_book_preview(dialog: Any) -> tuple[PreviewDocument, dict[str, Any]]:
    """Record every section into one shared detached document with native page breaks."""
    items = list(dialog.book.get_item_list())
    if not items:
        raise ValidationError(_("Add sections to the book before previewing it."))
    if len(items) > MAX_BOOK_PREVIEW_SECTIONS:
        raise ValidationError(
            _("This book has too many sections for an interactive preview.")
        )
    unsupported = [
        item.get_translated_name() for item in items if not section_supported(item)
    ]
    if unsupported:
        raise ValidationError(
            _("The complete book cannot be previewed. Unsupported sections: %s")
            % ", ".join(unsupported)
        )
    snapshot = capture_book(dialog)
    plugin = dialog.format_menu.get_active_plugin()
    if not supported_renderer(plugin.get_basedoc()) or snapshot["document_options"]:
        raise ValidationError(
            _("This book format or its document options need a preview adapter.")
        )
    metric, name, orientation, dimensions = snapshot["paper"]
    width, height, left, right, top, bottom = dimensions
    paper = PaperStyle(
        PaperSize(name, height, width), orientation, left, right, top, bottom
    )
    if paper.get_usable_width() <= 0 or paper.get_usable_height() <= 0:
        raise ValidationError(_("The book margins leave no printable area."))
    database = CacheProxyDb(dialog.db)
    selected_styles = StyleSheet()
    detached = []
    with preserve_date_displayers(), report_callback_errors() as errors:
        for item, saved in zip(items, snapshot["sections"]):
            options = type(item.option_class)(item.get_name(), database)
            options.is_preview = True
            options.handler = OptionHandler(options.name, options.options_dict)
            options.handler.options_dict.update(deepcopy(saved["handler_values"]))
            for option_name, payload in saved["options"].items():
                option = options.menu.get_option_by_name(option_name)
                if option is None:
                    raise ValidationError(_("A book section's option schema changed."))
                option.set_value(deepcopy(payload["value"]))
            if errors or menu_snapshot(options, database) != saved["options"]:
                raise ValidationError(
                    _("Book section options could not be copied safely: %s")
                    % saved["name"]
                )
            options.parse_user_options()
            options.handler.set_default_stylesheet_name(saved["style"][0])
            options.handler.set_format_name(plugin.get_extension())
            options.handler.set_paper_metric(metric)
            options.handler.set_paper_name(name)
            options.handler.set_orientation(orientation)
            options.handler.set_custom_paper_size([width, height])
            options.handler.set_margins([left, right, top, bottom])
            options.set_output("")
            section = SimpleNamespace(
                option_class=options,
                get_style_name=lambda saved=saved: saved["style"][0],
            )
            if options.handler.get_stylesheet_savefile() != saved["style"][1]:
                raise ValidationError(
                    _("The section's saved stylesheet location changed.")
                )
            append_styles(selected_styles, section)
            detached.append(
                (item.get_name(), item.get_write_item(), options, saved["name"])
            )
        document = PreviewDocument(deepcopy(selected_styles), paper)
        document.EXT = plugin.get_extension()
        with TemporaryDirectory(prefix="gramps-book-preview-") as directory:
            document.open(str(Path(directory) / ("preview." + document.EXT)))
            reports = []
            for ident, report_class, options, section_name in detached:
                options.set_document(document)
                if ident in ("kinship_report", "birthday_report"):
                    require_supported_relationship_calculator(options)
                try:
                    with preserve_relationship_calculator(ident):
                        report = report_class(database, options, PreviewUser())
                        prepare_preview_report(report, ident, options)
                    reports.append((ident, report, section_name))
                except Exception as error:
                    raise ValidationError(
                        _("Could not prepare book section %(section)s: %(error)s")
                        % {
                            "section": section_name,
                            "error": str(error) or type(error).__name__,
                        }
                    ) from error
            document.init()
            for index, (ident, report, section_name) in enumerate(reports):
                try:
                    with preserve_relationship_calculator(ident):
                        if index:
                            document.page_break()
                        report.begin_report()
                        report.write_report()
                        require_book_work_limit(document)
                except Exception as error:
                    raise ValidationError(
                        _("Could not preview book section %(section)s: %(error)s")
                        % {
                            "section": section_name,
                            "error": str(error) or type(error).__name__,
                        }
                    ) from error
            document.close()
        if errors or capture_book(dialog) != snapshot:
            raise ValidationError(_("The book changed while its preview was created."))
    return document, snapshot


# -------------------------------------------------------------------------
# BookPreview
# -------------------------------------------------------------------------
class BookPreview(ReportPreview):
    """Reuse native page navigation for one complete ordered-book preview."""

    def __init__(self, dialog: Any) -> None:
        """Observe book controls and original section options without changing them."""
        super().__init__(dialog, None)
        self.get_children()[0].set_text(_("Book preview"))
        self.drawing.get_accessible().set_name(_("Complete book page preview"))
        for item in dialog.book.get_item_list():
            menu = getattr(item.option_class, "menu", None)
            if menu is not None:
                for name in menu.get_all_option_names():
                    option = menu.get_option_by_name(name)
                    self.connections.append(
                        (option, option.connect("value-changed", self.cb_changed))
                    )

    def supported(self) -> bool:
        """Require complete native section coverage and a shared page renderer."""
        items = self.dialog.book.get_item_list()
        return bool(
            self.tree_available()
            and 0 < len(items) <= MAX_BOOK_PREVIEW_SECTIONS
            and supported_renderer(
                self.dialog.format_menu.get_active_plugin().get_basedoc()
            )
            and all(section_supported(item) for item in items)
        )

    def cb_changed(self, *args: Any) -> None:
        """Invalidate the whole book and explain why an incomplete preview is refused."""
        super().cb_changed(*args)
        if self.closed or not self.tree_available():
            return
        items = self.dialog.book.get_item_list()
        unsupported = [
            item.get_translated_name() for item in items if not section_supported(item)
        ]
        if not items:
            self.status.set_text(_("Add sections to the book before previewing it."))
        elif len(items) > MAX_BOOK_PREVIEW_SECTIONS:
            self.status.set_text(
                _(
                    "This book has too many sections for an interactive preview. Normal book generation remains available."
                )
            )
        elif unsupported:
            self.status.set_text(
                _("Complete book preview is unavailable. Unsupported sections: %s")
                % ", ".join(unsupported)
            )

    def record_document(self) -> tuple[PreviewDocument, dict[str, Any]]:
        """Record every supported section into the same detached native page model."""
        return record_book_preview(self.dialog)

    def capture_snapshot(self) -> dict[str, Any]:
        """Recheck the ordered book composition before exposing paginated pages."""
        return capture_book(self.dialog)


def attach_book_preview(dialog: Any) -> BookPreview:
    """Attach the aggregate page pane before the native Generate Book dialog loop."""
    pane = BookPreview(dialog)
    attach_preview(dialog, None, pane)
    return pane
