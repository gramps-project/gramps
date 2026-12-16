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
"""Privacy-screened branch projection and temporary Family Echo diagrams."""

# -------------------------------------------------------------------------
# Standard Python modules
# -------------------------------------------------------------------------
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
import re
from threading import Event
from time import monotonic
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

# -------------------------------------------------------------------------
# Gramps modules
# -------------------------------------------------------------------------
from gramps.gen.const import GRAMPS_LOCALE as glocale
from gramps.gen.db.base import DbReadBase
from gramps.gen.errors import ValidationError
from gramps.gen.lib import ChildRefType, Date, EventType, Person
from gramps.gen.types import PersonHandle
from gramps.gen.utils.hints import year_interval
from gramps.gen.utils.recordsearch import _NoRedirects, _read, _text

_ = glocale.translation.gettext
_STALE = _("The tree, selection or privacy settings changed. Prepare a new preview.")


def _public_identity(database: DbReadBase, person: Person) -> tuple[str, int] | None:
    """Require a public primary name and a dated, public primary death record."""
    name = person.get_primary_name()
    reference = person.get_death_ref()
    if (
        person.get_privacy()
        or name.get_privacy()
        or not (name.get_first_name().strip() or name.get_surname().strip())
        or not reference
        or not reference.ref
        or reference.get_privacy()
        or not reference.get_role().is_primary()
    ):
        return None
    death = database.get_event_from_handle(reference.ref)
    if (
        not death
        or death.handle != reference.ref
        or death.get_privacy()
        or death.get_type() != EventType.DEATH
    ):
        return None
    recorded = death.get_date_object()
    interval = year_interval(recorded)
    if (
        not interval
        or recorded.get_modifier() != Date.MOD_NONE
        or recorded.get_slash()
        or not 0 < interval[1] < date.today().year
    ):
        return None
    value = name.get_gedcom_name().strip()
    if (
        "@" in value
        or value.count("/") != 2
        or "/" in name.get_surname()
        or len(value.encode("utf-8")) > 235
        or not value.isprintable()
    ):
        return None
    return value, interval[1]


def _birth_year(database: DbReadBase, person: Person, death_year: int) -> int | None:
    """Omit ambiguous, protected or unconfirmed births, including baptisms."""
    reference = person.get_birth_ref()
    if (
        not reference
        or not reference.ref
        or reference.get_privacy()
        or not reference.get_role().is_primary()
    ):
        return None
    birth = database.get_event_from_handle(reference.ref)
    if (
        not birth
        or birth.handle != reference.ref
        or birth.get_privacy()
        or birth.get_type() != EventType.BIRTH
    ):
        return None
    recorded = birth.get_date_object()
    interval = year_interval(recorded)
    if (
        not interval
        or recorded.get_modifier() != Date.MOD_NONE
        or recorded.get_slash()
        or not 0 < interval[0] <= death_year
    ):
        return None
    return interval[0]


def public_branch(
    database: DbReadBase, active: PersonHandle, *, publication_depth: int | None = None
) -> str:
    """Keep temporary diagrams undated; include public years only for publication."""
    if publication_depth is not None and (
        type(publication_depth) is not int or not 0 <= publication_depth <= 6
    ):
        raise ValidationError(_("Choose between zero and six generations of parents."))
    people: dict[PersonHandle, list[str]] = {}
    families: list[list[str]] = []

    def visit(handle: PersonHandle, depth: int) -> str:
        """Stop at a restricted branch rather than connecting across omissions."""
        if not handle:
            return ""
        if handle in people:
            raise ValidationError(_("Repeated ancestors require a manual tree review."))
        person = database.get_person_from_handle(handle)
        if not person or person.handle != handle:
            return ""
        identity = _public_identity(database, person)
        if not identity:
            return ""
        name, death_year = identity
        code = f"@I{len(people) + 1}@"
        lines = people[handle] = [f"0 {code} INDI", f"1 NAME {name}"]
        if publication_depth is None:
            lines.append("1 DEAT Y")
        else:
            birth_year = _birth_year(database, person, death_year)
            if birth_year:
                lines.extend(("1 BIRT", f"2 DATE {birth_year}"))
            lines.extend(("1 DEAT", f"2 DATE {death_year}"))
        family_handle = person.get_main_parents_family_handle()
        if not depth or not family_handle:
            return code
        family = database.get_family_from_handle(family_handle)
        if not family or family.handle != family_handle or family.get_privacy():
            return code
        children = [
            child for child in family.get_child_ref_list() if child.ref == handle
        ]
        if len(children) != 1 or children[0].get_privacy():
            return code
        child = children[0]
        parents = []
        for role, parent, relation in (
            ("HUSB", family.get_father_handle(), child.get_father_relation()),
            ("WIFE", family.get_mother_handle(), child.get_mother_relation()),
        ):
            if parent and relation == ChildRefType.BIRTH:
                parent_code = visit(parent, depth - 1)
                if parent_code:
                    parents.append((role, parent, parent_code))
        if parents:
            unit = f"@F{len(families) + 1}@"
            people[handle].append(f"1 FAMC {unit}")
            lines = [f"0 {unit} FAM"]
            for role, parent, parent_code in parents:
                people[parent].append(f"1 FAMS {unit}")
                lines.append(f"1 {role} {parent_code}")
            families.append([*lines, f"1 CHIL {code}"])
        return code

    if not visit(active, 2 if publication_depth is None else publication_depth):
        raise ValidationError(
            _(
                "Choose a public person with a public name and a primary death record dated before this year."
            )
        )
    lines = [
        "0 HEAD",
        "1 SOUR Gramps",
        "1 SUBM @S1@",
        "1 GEDC",
        "2 VERS 5.5.1",
        "2 FORM LINEAGE-LINKED",
        "1 CHAR UTF-8",
        "0 @S1@ SUBM",
        "1 NAME Anonymous",
    ]
    for record in (*people.values(), *families):
        lines.extend(record)
    return "\n".join([*lines, "0 TRLR", ""])


# -------------------------------------------------------------------------
# EchoPreview
# -------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class EchoPreview:
    """Keep the database and exact review on the GTK thread only."""

    database: DbReadBase
    active: PersonHandle
    revision: int
    text: str

    @classmethod
    def capture(
        cls, database: DbReadBase, active: PersonHandle | None
    ) -> "EchoPreview":
        """Build a fresh local preview, never a request."""
        revision = getattr(database, "has_changed", None)
        if not active or not database.is_open() or type(revision) is not int:
            raise ValidationError(
                _("Select a person in an open tree with revision tracking.")
            )
        return cls(database, active, revision, public_branch(database, active))

    def reviewed_text(self, database: DbReadBase, active: PersonHandle | None) -> str:
        """Recheck every projected field and all privacy gates before handing off."""
        if (
            database is not self.database
            or active != self.active
            or self.capture(database, active) != self
        ):
            raise ValidationError(_STALE)
        return self.text


def request_view(text: str, cancelled: Event) -> str:
    """Submit one user-initiated temporary view, without redirects or retries."""
    if cancelled.is_set() or not text or len(text.encode("utf-8")) > 4096:
        raise ValidationError(_("The diagram request was not sent."))
    payload = urlencode(
        {"format": "json", "operation": "temp_view", "family": text, "focus": "@I1@"}
    )
    request = Request(
        "https://www.familyecho.com/api/",
        data=payload.encode("ascii"),
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        deadline = monotonic() + 20
        opener = build_opener(_NoRedirects())
        if cancelled.is_set():
            raise ValidationError(_("The diagram request was not sent."))
        with opener.open(request, timeout=8) as response:
            data = _read(response, cancelled, deadline)
        if not isinstance(data, dict) or "error" in data:
            raise ValueError
        url = _text(data.get("url"), 2048)
        link = urlsplit(url)
        if (
            link.scheme != "https"
            or link.netloc not in ("www.familyecho.com", "familyecho.com")
            or link.path not in ("", "/")
            or link.fragment
            or not re.fullmatch(r"[A-Za-z0-9_.~=&+-]+", link.query)
        ):
            raise ValueError
        return url
    except (HTTPException, OSError, RecursionError, ValueError, ValidationError):
        raise ValidationError(
            _(
                "No usable viewer link was returned. Family Echo may have received the diagram. No retry was made."
            )
        ) from None
