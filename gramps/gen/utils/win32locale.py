# -*- coding: utf-8 -*-
#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2023       John Ralls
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
win32locale provides l18n setup for the Microsoft Windows platform.
"""

from __future__ import annotations

from collections.abc import Container, Iterator
from ctypes import CDLL, c_char_p, c_wchar_p
import locale
import logging
import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .grampslocale import GrampsLocale

LOG = logging.getLogger("." + __name__)
LOG.propagate = True


# Map of languages for converting to Microsoft locales and naming
# locales for display to the user.  It's important to add to this list
# when a new translation is added.  Note the dummy _(): That's just to
# get xgettext to include the string in gramps.pot; actual translation
# is done in _get_language_string() below.
# (The gramps officially-supported language list is ALL_LINGUAS in setup.py)
def _(msgid: str) -> str:
    """Mark a language name for extraction before gettext is initialised."""
    return msgid


_LOCALE_NAMES: dict[str, tuple[str | None, str | None, str]] = {
    "ar": ("Arabic_Saudi Arabia", "1256", _("Arabic")),
    # Windows has no translation for Bashkir
    "ba": (None, None, _("Bashkir")),
    "bg": ("Bulgarian_Bulgaria", "1251", _("Bulgarian")),
    # Windows has no translation for Breton
    "br": (None, None, _("Breton")),
    "ca": ("Catalan_Spain", "1252", _("Catalan")),
    "cs": ("Czech_Czech Republic", "1250", _("Czech")),
    "da": ("Danish_Denmark", "1252", _("Danish")),
    "de": ("German_Germany", "1252", _("German")),
    "de_AT": ("German_Austria", "1252", _("German (Austria)")),
    "el": ("Greek_Greece", "1253", _("Greek")),
    "en": ("English_United States", "1252", _("English (USA)")),
    "en_GB": ("English_United Kingdom", "1252", _("English")),
    # Windows has no translation for Esperanto
    "eo": (None, None, _("Esperanto")),
    "es": ("Spanish_Spain", "1252", _("Spanish")),
    "fa": ("Farsi_Iran", "1256", _("Farsi")),
    "fi": ("Finnish_Finland", "1252", _("Finnish")),
    "fr": ("French_France", "1252", _("French")),
    # Windows has no translation for Gaelic
    "ga": (None, None, _("Gaelic")),
    "gl": ("Galician_Spain", "1252", _("Galician")),
    "he": ("Hebrew_Israel", "1255", _("Hebrew")),
    "hr": ("Croatian_Croatia", "1250", _("Croatian")),
    "hu": ("Hungarian_Hungary", "1250", _("Hungarian")),
    "id": ("Indonesian", "1057", _("Indonesian")),
    "is": ("Icelandic", "1252", _("Icelandic")),
    "it": ("Italian_Italy", "1252", _("Italian")),
    "ja": ("Japanese_Japan", "932", _("Japanese")),
    "ko": ("Korean_Korea", "949", _("Korean")),
    "lt": ("Lithuanian_Lithuania", "1252", _("Lithuanian")),
    # Windows has no translation for Macedonian
    "mk": (None, None, _("Macedonian")),
    "nb": ("Norwegian_Norway", "1252", _("Norwegian Bokmal")),
    "nl": ("Dutch_Netherlands", "1252", _("Dutch")),
    "nn": ("Norwegian-Nynorsk_Norway", "1252", _("Norwegian Nynorsk")),
    "pl": ("Polish_Poland", "1250", _("Polish")),
    "pt_BR": ("Portuguese_Brazil", "1252", _("Portuguese (Brazil)")),
    "pt_PT": ("Portuguese_Portugal", "1252", _("Portuguese (Portugal)")),
    "ro": ("Romanian_Romania", "1250", _("Romanian")),
    "ru": ("Russian_Russia", "1251", _("Russian")),
    "sk": ("Slovak_Slovakia", "1250", _("Slovak")),
    "sl": ("Slovenian_Slovenia", "1250", _("Slovenian")),
    "sq": ("Albanian_Albania", "1250", _("Albanian")),
    "sr": ("Serbian(Cyrillic)_Serbia and Montenegro", "1251", _("Serbian")),
    "sv": ("Swedish_Sweden", "1252", _("Swedish")),
    # Windows has no codepage for Tamil
    "ta": (None, None, _("Tamil")),
    "tr": ("Turkish_Turkey", "1254", _("Turkish")),
    "uk": ("Ukrainian_Ukraine", "1251", _("Ukrainian")),
    "vi": ("Vietnamese_Vietnam", "1258", _("Vietnamese")),
    "zh_CN": ("Chinese_China", "936", _("Chinese (Simplified)")),
    "zh_HK": ("Chinese_Hong Kong", "950", _("Chinese (Hong Kong)")),
    "zh_TW": ("Chinese_Taiwan", "950", _("Chinese (Traditional)")),
}


def _check_mswin_locale(
    loc: str | None,
) -> tuple[str | None, tuple[str, str] | None]:
    """Resolve a translation separately from its optional Windows locale."""
    if not loc:
        return None, None
    code = loc.partition(".")[0].partition("@")[0].replace("-", "_")
    language, _, region = code.partition("_")
    language = language.lower()
    code = f"{language}_{region.upper()}" if region else language
    if language == "en" and region and code != "en_US":
        code = "en_GB"
    if code not in _LOCALE_NAMES:
        code = language
    if code not in _LOCALE_NAMES:
        return None, None
    name, encoding, _ = _LOCALE_NAMES[code]
    return code, (name, encoding) if name and encoding else None


def _check_mswin_locale_reverse(loc: str | None) -> tuple[str | None, str | None]:
    """Accept Windows display names, POSIX codes and unset system locales."""
    if not loc:
        return None, None
    language, _, region = loc.partition("_")
    if language == "English" and region and region != "United States":
        return "en_GB", "1252"
    for code, (name, encoding, _) in _LOCALE_NAMES.items():
        if loc == name:
            return code, encoding
    for code, (_, encoding, label) in _LOCALE_NAMES.items():
        if language == label:
            return code, encoding
    resolved, native = _check_mswin_locale(loc)
    return resolved, native[1] if native else None


def _set_lang(glocale: GrampsLocale) -> None:
    """Keep requested translations usable even without a matching CRT locale."""
    lang, native = _check_mswin_locale(os.environ.get("LANG"))
    if lang and native:
        try:
            locale.setlocale(locale.LC_ALL, ".".join(native))
        except locale.Error:
            LOG.debug("Windows does not support the %s locale", lang)
        else:
            glocale.lang = lang
            glocale.encoding = native[1]
            return
    if glocale.lang and not lang:
        return
    try:
        locale.setlocale(locale.LC_ALL, "")
        system_name, system_encoding = locale.getlocale()
    except (locale.Error, ValueError):
        system_name, system_encoding = None, None
    system_lang, encoding = _check_mswin_locale_reverse(system_name)
    glocale.lang = lang or system_lang or "C"
    glocale.encoding = encoding or system_encoding or "cp1252"


def _set_languages(glocale: GrampsLocale) -> None:
    """Prefer an explicit translation list over the message locale."""
    available = [
        translation
        for code in os.environ.get("LANGUAGE", "").split(":")
        if code and (translation := glocale.check_available_translations(code))
    ]
    if available:
        glocale.language = available
    elif message := glocale.check_available_translations(os.environ.get("LC_MESSAGES")):
        glocale.language = [message]
    elif not glocale.language:
        glocale.language = [glocale.lang[:5]]


def _set_collation(
    glocale: GrampsLocale, have_icu: bool, icu_locales: Container[str] | None
) -> None:
    """Use a supported ICU or CRT sort order without changing the UI language."""
    requested = os.environ.get("COLLATION", "")
    if have_icu:
        glocale.collation = glocale.lang
        if requested and icu_locales and requested[:2] in icu_locales:
            glocale.collation = requested
        return
    for code in dict.fromkeys((requested, glocale.lang, "C")):
        _, native = _check_mswin_locale(code)
        if not native and code != "C":
            continue
        collation = ".".join(native) if native else "C"
        try:
            locale.setlocale(locale.LC_COLLATE, collation)
        except locale.Error:
            continue
        glocale.collation = collation
        return
    glocale.collation = None


def _set_calendar(glocale: GrampsLocale) -> None:
    """Use the requested calendar language when its translation is available."""
    # We can't import datahandler stuff or we'll get a circular
    # dependency, so we rely on the available translations list
    if "LC_TIME" in os.environ:
        glocale.calendar = (
            glocale.check_available_translations(os.environ["LC_TIME"]) or glocale.lang
        )
    else:
        glocale.calendar = glocale.lang


def win32_locale_init_from_env(
    glocale: GrampsLocale, have_icu: bool, icu_locales: Container[str] | None
) -> None:
    """
    The Windows implementation of Python ignores environment
    variables when setting the locale; it only pays attention to
    the control panel language settings -- which for practical
    purposes limits one to the language for which one purchased
    Windows. This function enables using alternative
    localizations.
    """
    _set_lang(glocale)
    _set_languages(glocale)
    _set_collation(glocale, have_icu, icu_locales)
    _set_calendar(glocale)


def _intl_libraries() -> Iterator[Path]:
    """Locate gettext within the application, GTK or UCRT runtime only."""
    executable = Path(sys.executable).parent
    directories = [executable / "runtime" / "lib", executable]
    for prefix in (Path(sys.prefix), Path(sys.base_prefix)):
        directories.extend((prefix / "Library" / "bin", prefix / "bin"))
    for directory in dict.fromkeys(directories):
        if not directory.is_absolute():
            continue
        for filename in ("libintl-8.dll", "intl-8.dll"):
            library = directory / filename
            try:
                if library.is_file() and library.resolve(strict=True) == library:
                    yield library
            except (OSError, RuntimeError):
                continue


def _bind_catalogue(library: CDLL, domain: bytes, directory: bytes) -> bool:
    """Bind Unicode paths and UTF-8 messages with the GNU gettext C ABI."""
    wide = getattr(library, "libintl_wbindtextdomain", None)
    bind = wide or library.bindtextdomain
    path_type = c_wchar_p if wide else c_char_p
    bind.argtypes = [c_char_p, path_type]
    bind.restype = path_type
    codeset = library.bind_textdomain_codeset
    codeset.argtypes = [c_char_p, c_char_p]
    codeset.restype = c_char_p
    select = library.textdomain
    select.argtypes = [c_char_p]
    select.restype = c_char_p
    return bool(
        bind(domain, directory.decode("utf-8") if wide else directory)
        and codeset(domain, b"UTF-8")
        and select(domain)
    )


def win32_locale_bindtextdomain(localedomain: bytes, localedir: bytes) -> None:
    """Set up GtkBuilder translations without searching PATH or the working folder."""
    for path in _intl_libraries():
        try:
            library = CDLL(str(path), winmode=0x900)
            if _bind_catalogue(library, localedomain, localedir):
                return
        except (OSError, AttributeError, UnicodeError):
            LOG.debug("Unable to initialise %s", path.name, exc_info=True)
    LOG.warning("Windows gettext binding unavailable; localisation will be incomplete")
