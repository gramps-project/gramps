#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2002-2006  Donald N. Allingham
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
# Python modules
#
# -------------------------------------------------------------------------
import os
import webbrowser
import sys
from dataclasses import dataclass
from urllib.parse import quote

# ------------------------------------------------------------------------
#
# Gramps modules
#
# ------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.const import URL_MANUAL_PAGE, URL_WIKISTRING
from gramps.gen.constfunc import is_quartz, mac
from gramps.gen.config import config

_ = glocale.translation.gettext

# list of manuals on wiki, map locale code to wiki extension, add language codes
# completely, or first part, so pt_BR if Brazilian portugeze wiki manual, and
# nl for Dutch (nl_BE, nl_NL language code)
MANUALS = {
    "de": "/de",
    "fi": "/fi",
    "fr": "/fr",
    "he": "/he",
    "mk": "/mk",
    "nl": "/nl",
    "ru": "/ru",
    "sk": "/sk",
    "sq": "/sq",
}


def manual_extension(language: str) -> str:
    """Resolve an existing exact or base-language manual without changing locales."""
    code = language.replace("-", "_").split(".", 1)[0].split("@", 1)[0]
    return MANUALS.get(code, MANUALS.get(code.split("_", 1)[0], ""))


EXTENSION = manual_extension(glocale.language[0])


def help_target(webpage: str = "", section: str = "") -> str:
    """Retain exact absolute URLs and resolve relative native wiki page anchors."""
    page = webpage or URL_MANUAL_PAGE
    if page.lower().startswith(("http://", "https://", "//")):
        if section and "#" not in page:
            return page + "#" + quote(section.replace(" ", "_"), safe="%")
        return page
    page, separator, embedded_section = page.partition("#")
    if separator:
        section = embedded_section
    if not page.endswith(tuple(MANUALS.values())):
        page += EXTENSION
    link = URL_WIKISTRING + quote(page, safe="/:%")
    if section:
        link += "#" + quote(section.replace(" ", "_"), safe="%").replace("%", ".")
    return link


# -------------------------------------------------------------------------
# UrlLaunchResult
# -------------------------------------------------------------------------
@dataclass(frozen=True)
class UrlLaunchResult:
    """The exact target and desktop acceptance, independent of page loading."""

    link: str
    accepted: bool
    failure: str = ""


def launch_url(link: str) -> UrlLaunchResult:
    """Request one exact desktop opening without automatic retries."""
    try:
        accepted = bool(webbrowser.open_new_tab(link))
    except Exception as error:
        return UrlLaunchResult(
            link,
            False,
            _("The desktop opening request failed (%s).") % type(error).__name__,
        )
    return UrlLaunchResult(
        link,
        accepted,
        "" if accepted else _("The desktop did not accept the opening request."),
    )


def recover_url(result: UrlLaunchResult, parent: object = None) -> bool:
    """Keep a failed target available for deliberate copy or retry in native GTK."""
    # GTK remains lazy so resolving a Help link does not require a display.
    from gi.repository import Gdk, Gtk

    if not isinstance(parent, Gtk.Window):
        parent = next(
            (
                window
                for window in Gtk.Window.list_toplevels()
                if window.get_visible() and window.is_active()
            ),
            None,
        )
    focus = parent.get_focus() if parent is not None else None
    parent_alive = [True]
    dialog = Gtk.Dialog(
        title=_("Link could not be opened"),
        transient_for=parent,
        modal=True,
        destroy_with_parent=parent is not None,
    )
    dialog.set_default_size(580, 320)
    dialog.get_style_context().add_class("gramps-managed-window")
    dialog.add_button(_("Copy link"), Gtk.ResponseType.ACCEPT)
    dialog.add_button(_("Retry opening"), Gtk.ResponseType.APPLY)
    dialog.add_button(_("Close"), Gtk.ResponseType.CLOSE)
    dialog.set_default_response(Gtk.ResponseType.CLOSE)

    def cb_parent_destroyed(window: Gtk.Window) -> None:
        """Retire retry and focus restoration with the captured native parent."""
        parent_alive[0] = False
        dialog.destroy()

    parent_connection = (
        parent.connect("destroy", cb_parent_destroyed) if parent is not None else None
    )
    content = dialog.get_content_area()
    content.set_border_width(16)
    content.set_spacing(12)
    explanation = Gtk.Label(
        label=_(
            "The exact link is retained below. Copy it to open manually, or "
            "retry the desktop request. A browser opening does not confirm "
            "that the page loaded."
        ),
        xalign=0,
    )
    explanation.set_line_wrap(True)
    explanation.set_max_width_chars(70)
    content.pack_start(explanation, False, False, 0)
    target = Gtk.TextView(editable=False, cursor_visible=True)
    target.set_wrap_mode(Gtk.WrapMode.CHAR)
    target_buffer = target.get_buffer()
    target_buffer.set_text(result.link)
    target.get_accessible().set_name(_("Exact link to open"))
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.add(target)
    content.pack_start(scroll, True, True, 0)
    status = Gtk.Label(label=result.failure, xalign=0)
    status.set_line_wrap(True)
    status.set_selectable(True)
    content.pack_start(status, False, False, 0)
    dialog.show_all()
    accepted = False
    try:
        while parent_alive[0]:
            response = dialog.run()
            if not parent_alive[0] or (parent is not None and not parent.get_visible()):
                break
            if response == Gtk.ResponseType.ACCEPT:
                try:
                    clipboard = Gtk.Clipboard.get_for_display(
                        dialog.get_display(), Gdk.SELECTION_CLIPBOARD
                    )
                    clipboard.set_text(result.link, -1)
                except Exception as error:
                    status.set_text(
                        _(
                            "Link copy failed (%s). Select the link "
                            "above to copy it manually."
                        )
                        % type(error).__name__
                    )
                else:
                    status.set_text(_("Link copied to the clipboard."))
            elif response == Gtk.ResponseType.APPLY:
                retry = launch_url(result.link)
                if retry.accepted:
                    accepted = True
                    break
                status.set_text(retry.failure)
            else:
                break
    finally:
        target_buffer.set_text("")
        dialog.destroy()
        if parent is not None and parent_alive[0]:
            parent.disconnect(parent_connection)
    if (
        parent is not None
        and parent_alive[0]
        and parent.get_visible()
        and focus is not None
        and focus.get_realized()
        and focus.get_toplevel() is parent
        and focus.is_sensitive()
    ):
        focus.grab_focus()
    return accepted


def display_help(webpage: str = "", section: str = "", parent: object = None) -> bool:
    """Open the exact manual target with recoverable native launch feedback."""
    return display_url(help_target(webpage, section), parent=parent)


def display_url(link: str, uistate: object = None, parent: object = None) -> bool:
    """Open an exact target and retain failure recovery without automatic retry."""
    result = launch_url(link)
    if result.accepted:
        return True
    if parent is None and uistate is not None:
        parent = getattr(uistate, "window", None)
    return recover_url(result, parent)
