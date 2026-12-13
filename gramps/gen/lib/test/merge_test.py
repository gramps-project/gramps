#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2011 Michiel D. Nauta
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

"""Unittest that tests the code involved in merging"""

import unittest
from unittest.mock import patch

from ...const import GRAMPS_LOCALE as glocale
from ...types import (
    CitationHandle,
    MediaHandle,
    NoteHandle,
    PersonGrampsID,
    PersonHandle,
    RepositoryHandle,
    TagHandle,
)
from .. import (
    Address,
    Attribute,
    AttributeType,
    ChildRef,
    ChildRefType,
    Citation,
    Date,
    Event,
    EventRef,
    EventRoleType,
    EventType,
    Family,
    FamilyRelType,
    LdsOrd,
    Media,
    MediaRef,
    Name,
    NameType,
    Note,
    NoteType,
    Person,
    PersonRef,
    Place,
    PlaceName,
    PlaceType,
    RepoRef,
    Repository,
    RepositoryType,
    Source,
    SrcAttribute,
    SrcAttributeType,
    StyledText,
    StyledTextTag,
    StyledTextTagType,
    Surname,
    Tag,
    Url,
    UrlType,
)
from ..addressbase import AddressBase
from ..attrbase import AttributeBase
from ..citationbase import CitationBase
from ..const import DIFFERENT, EQUAL, IDENTICAL
from ..ldsordbase import LdsOrdBase
from .. import DNAAttribute, DNAAttributeType
from ..dnamatch import DNAMatch
from ..dnasegment import DNASegment
from ..mediabase import MediaBase
from ..notebase import NoteBase
from ..predictedrelationship import PredictedRelationship
from ..privacybase import PrivacyBase
from ..sharedancestor import SharedAncestor
from ..surnamebase import SurnameBase
from ..tagbase import TagBase
from ..urlbase import UrlBase


class PrivacyBaseTest:
    def test_privacy_merge(self):
        self.assertEqual(self.phoenix.serialize(), self.titanic.serialize())
        self.titanic.set_privacy(True)
        self.ref_obj.set_privacy(True)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class NoteBaseTest:
    def test_note_merge(self):
        note_handle = "123456"
        self.titanic.add_note(note_handle)
        self.ref_obj.add_note(note_handle)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class CitationBaseTest:
    def test_citation_merge(self):
        citation = Citation()
        citation.set_reference_handle("123456")
        citation.set_page("p.10")
        self.titanic.add_citation(citation.handle)
        self.ref_obj.add_citation(citation.handle)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class MediaBaseTest:
    def test_media_merge(self):
        mediaref = MediaRef()
        mediaref.set_reference_handle("123456")
        self.titanic.add_media_reference(mediaref)
        self.ref_obj.add_media_reference(mediaref)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class AttrBaseTest:
    def test_attribute_merge(self):
        attr = Attribute()
        attr.set_type(AttributeType.AGE)
        attr.set_value(10)
        self.titanic.add_attribute(attr)
        self.ref_obj.add_attribute(attr)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class UrlBaseTest:
    def test_url_merge(self):
        url = Url()
        url.set_path("http://example.com")
        self.titanic.add_url(url)
        self.ref_obj.add_url(url)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


# ===========================================================


class PrivacyCheck(unittest.TestCase):
    def test_privacy(self):
        known_values = (
            (False, False, False),
            (True, False, True),
            (False, True, True),
            (True, True, True),
        )
        phoenix = PrivacyBase()
        titanic = PrivacyBase()
        for value1, value2, value_merge in known_values:
            phoenix.set_privacy(value1)
            titanic.set_privacy(value2)
            phoenix._merge_privacy(titanic)
            self.assertEqual(phoenix.get_privacy(), value_merge)


class UrlCheck(unittest.TestCase, PrivacyBaseTest):
    def setUp(self):
        self.phoenix = Url()
        self.phoenix.set_path("http://example1.com")
        self.phoenix.set_description("hello world")
        self.phoenix.set_type(UrlType.WEB_HOME)
        self.titanic = Url(self.phoenix)
        self.ref_obj = Url(self.phoenix)

    def test_path_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_path("http://example2.com")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_type_equivalence(self):
        self.titanic.set_type(UrlType.UNKNOWN)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_desc_equivalence(self):
        self.titanic.set_description("goodby")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)

    def test_merge_path(self):
        self.titanic.set_path("example2.com")
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.is_equal(self.ref_obj), True)


class UrlBaseCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = UrlBase()
        self.titanic = UrlBase()
        url = Url()
        url.set_path("example.com")
        self.phoenix.add_url(url)

    def test_identical(self):
        ref_url_list = UrlBase(self.phoenix)
        url = Url()
        url.set_path("example.com")
        self.titanic.add_url(url)
        self.phoenix._merge_url_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), ref_url_list.serialize())

    def test_equal(self):
        ref_url_list = UrlBase(self.phoenix)
        ref_url = ref_url_list.get_url_list()[0]
        ref_url.set_privacy(True)
        url = Url()
        url.set_path("example.com")
        url.set_privacy(True)
        self.titanic.add_url(url)
        self.phoenix._merge_url_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), ref_url_list.serialize())

    def test_different(self):
        ref_url_list = UrlBase(self.phoenix)
        url = Url()
        url.set_path("other.com")
        ref_url_list.add_url(url)
        self.titanic.add_url(url)
        self.phoenix._merge_url_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), ref_url_list.serialize())


class AddressCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest):
    def setUp(self):
        self.phoenix = Address()
        self.phoenix.set_city("Amsterdam")
        self.titanic = Address(self.phoenix)
        self.ref_obj = Address(self.phoenix)

    def test_location_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_city("Rotterdam")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_date_equivalence(self):
        date = Date()
        date.set_yr_mon_day(1999, 12, 5)
        self.titanic.set_date_object(date)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)

    def test_location_merge(self):
        self.titanic.set_city("Rotterdam")
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.is_equal(self.ref_obj), True)


class AddressBaseCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = AddressBase()
        self.titanic = AddressBase()
        self.ref_list = AddressBase()
        address = Address()
        address.set_city("Amsterdam")
        self.phoenix.add_address(address)

    def test_identical(self):
        address = Address()
        address.set_city("Amsterdam")
        self.ref_list.add_address(address)
        self.titanic.add_address(address)
        self.phoenix._merge_address_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_equal(self):
        note_handle = "123456"
        address = Address()
        address.set_city("Amsterdam")
        address.add_note(note_handle)
        self.titanic.add_address(address)
        self.ref_list.add_address(address)
        self.phoenix._merge_address_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_different(self):
        address = Address()
        address.set_country("Netherlands")
        self.titanic.add_address(address)
        self.ref_list = AddressBase(self.phoenix)
        self.ref_list.add_address(address)
        self.phoenix._merge_address_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class AttributeCheck(
    unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest
):
    def setUp(self):
        self.phoenix = Attribute()
        self.phoenix.set_type(AttributeType.AGE)
        self.phoenix.set_value(10)
        self.titanic = Attribute(self.phoenix)
        self.ref_obj = Attribute(self.phoenix)

    def test_type_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_type(AttributeType.MOTHER_AGE)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_value_equivalence(self):
        self.titanic.set_value(12)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)

    def test_value_merge(self):
        self.titanic.set_value(12)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.is_equal(self.ref_obj), True)


class AttributeBaseCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = AttributeBase()
        self.titanic = AttributeBase()
        self.ref_list = AttributeBase()
        attr = Attribute()
        attr.set_type(AttributeType.AGE)
        attr.set_value(10)
        self.phoenix.add_attribute(attr)

    def test_identical(self):
        attr = Attribute()
        attr.set_type(AttributeType.AGE)
        attr.set_value(10)
        self.ref_list.add_attribute(attr)
        self.titanic.add_attribute(attr)
        self.phoenix._merge_attribute_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_equal(self):
        note_handle = "123456"
        attr = Attribute()
        attr.set_type(AttributeType.AGE)
        attr.set_value(10)
        attr.add_note(note_handle)
        self.titanic.add_attribute(attr)
        self.ref_list.add_attribute(attr)
        self.phoenix._merge_attribute_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_different(self):
        attr = Attribute()
        attr.set_type(AttributeType.AGE)
        attr.set_value(12)
        self.titanic.add_attribute(attr)
        self.ref_list = AttributeBase(self.phoenix)
        self.ref_list.add_attribute(attr)
        self.phoenix._merge_attribute_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class ChildRefCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest):
    def setUp(self):
        self.phoenix = ChildRef()
        self.phoenix.set_reference_handle("123456")
        self.phoenix.set_father_relation(ChildRefType.UNKNOWN)
        self.phoenix.set_mother_relation(ChildRefType.UNKNOWN)
        self.titanic = ChildRef()
        self.titanic.set_reference_handle("123456")
        self.titanic.set_father_relation(ChildRefType.UNKNOWN)
        self.titanic.set_mother_relation(ChildRefType.UNKNOWN)
        self.ref_obj = ChildRef()
        self.ref_obj.set_reference_handle("123456")
        self.ref_obj.set_father_relation(ChildRefType.UNKNOWN)
        self.ref_obj.set_mother_relation(ChildRefType.UNKNOWN)

    def test_handle_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_reference_handle("654321")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)

    def test_mrel_merge(self):
        self.titanic.set_mother_relation(ChildRefType.BIRTH)
        self.ref_obj.set_mother_relation(ChildRefType.BIRTH)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.is_equal(self.ref_obj), True)

    def test_frel_merge(self):
        self.titanic.set_father_relation(ChildRefType.ADOPTED)
        self.ref_obj.set_father_relation(ChildRefType.ADOPTED)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.is_equal(self.ref_obj), True)


class EventCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    NoteBaseTest,
    CitationBaseTest,
    MediaBaseTest,
    AttrBaseTest,
):
    def setUp(self):
        self.phoenix = Event()
        self.phoenix.set_description("hello world")
        self.titanic = Event(self.phoenix)
        self.ref_obj = Event(self.phoenix)


class EventRefCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, AttrBaseTest):
    def setUp(self):
        self.phoenix = EventRef()
        self.phoenix.set_reference_handle("123456")
        self.titanic = EventRef(self.phoenix)
        self.ref_obj = EventRef(self.phoenix)

    def test_handle_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_reference_handle("654321")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_role_equivalence(self):
        self.titanic.set_role(EventRoleType.WITNESS)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)

    def test_replace(self):
        attr1 = Attribute()
        attr1.set_type(AttributeType.AGE)
        attr1.set_value(10)
        citation1 = Citation()
        citation1.set_reference_handle("123456")
        citation1.set_page("p.10")
        citation2 = Citation()
        citation2.set_reference_handle("234567")
        citation2.set_page("p.20")
        attr1.add_citation(citation1.handle)
        attr1.add_citation(citation2.handle)
        attr2 = Attribute()
        attr2.set_type(AttributeType.AGE)
        attr2.set_value(10)
        citation3 = Citation()
        citation3.set_reference_handle("123456")
        citation3.set_page("p.10")
        citation4 = Citation()
        citation4.set_reference_handle("654321")
        citation4.set_page("p.20")
        attr2.add_citation(citation3.handle)
        attr2.add_citation(citation4.handle)
        self.phoenix.add_attribute(attr1)
        self.ref_obj.add_attribute(attr2)
        self.phoenix.replace_citation_references("234567", "654321")
        self.assertTrue(self.phoenix.is_equal(self.ref_obj))


class FamilyCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    NoteBaseTest,
    CitationBaseTest,
    MediaBaseTest,
    AttrBaseTest,
):
    def setUp(self):
        self.phoenix = Family()
        self.phoenix.set_father_handle(PersonHandle("123456"))
        self.phoenix.set_mother_handle(PersonHandle("654321"))
        self.phoenix.set_relationship(FamilyRelType.MARRIED)
        self.titanic = Family()
        self.titanic.set_father_handle(PersonHandle("123456"))
        self.titanic.set_mother_handle(PersonHandle("654321"))
        self.titanic.set_relationship(FamilyRelType.MARRIED)
        self.ref_obj = Family()
        self.ref_obj.set_father_handle(PersonHandle("123456"))
        self.ref_obj.set_mother_handle(PersonHandle("654321"))
        self.ref_obj.set_relationship(FamilyRelType.MARRIED)

    def test_relation_merge(self):
        self.phoenix.set_relationship(FamilyRelType.UNKNOWN)
        self.titanic.set_relationship(FamilyRelType.UNMARRIED)
        self.ref_obj.set_relationship(FamilyRelType.UNMARRIED)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventref_merge(self):
        evtref = EventRef()
        evtref.set_role(EventRoleType.WITNESS)
        self.titanic.add_event_ref(evtref)
        self.ref_obj.add_event_ref(evtref)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_ldsord_merge(self):
        ldsord = LdsOrd()
        ldsord.set_temple("London")
        self.titanic.add_lds_ord(ldsord)
        self.ref_obj.add_lds_ord(ldsord)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_childref_merge(self):
        childref = ChildRef()
        childref.set_reference_handle("123456")
        self.titanic.add_child_ref(childref)
        self.ref_obj.add_child_ref(childref)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergechildref_identical(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("123456")
        childref2 = ChildRef()
        childref2.set_reference_handle("123456")
        childref3 = ChildRef()
        childref3.set_reference_handle("123456")
        self.phoenix.add_child_ref(childref1)
        self.titanic.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.phoenix._merge_child_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergechildref_equal(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("123456")
        childref2 = ChildRef()
        childref2.set_reference_handle("123456")
        childref2.add_note("N1")
        childref3 = ChildRef()
        childref3.set_reference_handle("123456")
        childref3.add_note("N1")
        self.phoenix.add_child_ref(childref1)
        self.titanic.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.phoenix._merge_child_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergechildref_different(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("123456")
        childref2 = ChildRef()
        childref2.set_reference_handle("654321")
        childref3 = ChildRef()
        childref3.set_reference_handle("123456")
        childref4 = ChildRef()
        childref4.set_reference_handle("654321")
        self.phoenix.add_child_ref(childref1)
        self.titanic.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.ref_obj.add_child_ref(childref4)
        self.phoenix._merge_child_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_childref_absent(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("234567")
        childref2 = ChildRef()
        childref2.set_reference_handle("345678")
        childref3 = ChildRef()
        childref3.set_reference_handle("765432")
        childref4 = ChildRef()
        childref4.set_reference_handle("345678")
        self.phoenix.add_child_ref(childref1)
        self.phoenix.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.ref_obj.add_child_ref(childref4)
        self.phoenix.replace_handle_reference("Person", "234567", "765432")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_childref_identical(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("234567")
        childref2 = ChildRef()
        childref2.set_reference_handle("765432")
        childref3 = ChildRef()
        childref3.set_reference_handle("765432")
        self.phoenix.add_child_ref(childref1)
        self.phoenix.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.phoenix.replace_handle_reference("Person", "234567", "765432")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_childref_equal(self):
        childref1 = ChildRef()
        childref1.set_reference_handle("234567")
        childref1.set_privacy(True)
        childref2 = ChildRef()
        childref2.set_reference_handle("765432")
        childref3 = ChildRef()
        childref3.set_reference_handle("765432")
        childref3.set_privacy(True)
        self.phoenix.add_child_ref(childref1)
        self.phoenix.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.phoenix.replace_handle_reference("Person", "234567", "765432")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_childref_different(self):
        # impossible, is_equivalent is only DIFFERENT if handles differ.
        childref1 = ChildRef()
        childref1.set_reference_handle("234567")
        childref1.set_mother_relation("Adopted")
        childref2 = ChildRef()
        childref2.set_reference_handle("765432")
        childref3 = ChildRef()
        childref3.set_reference_handle("765432")
        self.phoenix.add_child_ref(childref1)
        self.phoenix.add_child_ref(childref2)
        self.ref_obj.add_child_ref(childref3)
        self.phoenix.replace_handle_reference("Person", "234567", "765432")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergeeventref_identical(self):
        eventref1 = EventRef()
        eventref1.set_role(EventRoleType.WITNESS)
        eventref2 = EventRef()
        eventref2.set_role(EventRoleType.WITNESS)
        eventref3 = EventRef()
        eventref3.set_role(EventRoleType.WITNESS)
        self.phoenix.add_event_ref(eventref1)
        self.titanic.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergeeventref_equal(self):
        eventref1 = EventRef()
        eventref1.set_role(EventRoleType.WITNESS)
        eventref2 = EventRef()
        eventref2.set_role(EventRoleType.WITNESS)
        eventref2.add_note("N1")
        eventref3 = EventRef()
        eventref3.set_role(EventRoleType.WITNESS)
        eventref3.add_note("N1")
        self.phoenix.add_event_ref(eventref1)
        self.titanic.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_mergeeventref_different(self):
        eventref1 = EventRef()
        eventref1.set_role(EventRoleType.WITNESS)
        eventref2 = EventRef()
        eventref2.set_role(EventRoleType.CLERGY)
        eventref3 = EventRef()
        eventref3.set_role(EventRoleType.WITNESS)
        eventref4 = EventRef()
        eventref4.set_role(EventRoleType.CLERGY)
        self.phoenix.add_event_ref(eventref1)
        self.titanic.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.ref_obj.add_event_ref(eventref4)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_absent(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref2 = EventRef()
        eventref2.set_reference_handle("234567")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        eventref4 = EventRef()
        eventref4.set_reference_handle("234567")
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.ref_obj.add_event_ref(eventref4)
        self.phoenix.replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_identical(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref2 = EventRef()
        eventref2.set_reference_handle("654321")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.phoenix.replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_equal(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref1.set_privacy(True)
        eventref2 = EventRef()
        eventref2.set_reference_handle("654321")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        eventref3.set_privacy(True)
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.phoenix.replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_different(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref1.set_role(EventRoleType.WITNESS)
        eventref2 = EventRef()
        eventref2.set_reference_handle("654321")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        eventref3.set_role(EventRoleType.WITNESS)
        eventref4 = EventRef()
        eventref4.set_reference_handle("654321")
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.ref_obj.add_event_ref(eventref3)
        self.ref_obj.add_event_ref(eventref4)
        self.phoenix.replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_order_first(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref2 = EventRef()
        eventref2.set_reference_handle("234567")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        eventref4 = EventRef()
        eventref4.set_reference_handle("123456")
        eventref5 = EventRef()
        eventref5.set_reference_handle("234567")
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.phoenix.add_event_ref(eventref3)
        self.ref_obj.add_event_ref(eventref4)
        self.ref_obj.add_event_ref(eventref5)
        self.phoenix.replace_handle_reference("Event", "654321", "123456")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_event_order_last(self):
        eventref1 = EventRef()
        eventref1.set_reference_handle("123456")
        eventref2 = EventRef()
        eventref2.set_reference_handle("234567")
        eventref3 = EventRef()
        eventref3.set_reference_handle("654321")
        eventref4 = EventRef()
        eventref4.set_reference_handle("234567")
        eventref5 = EventRef()
        eventref5.set_reference_handle("654321")
        self.phoenix.add_event_ref(eventref1)
        self.phoenix.add_event_ref(eventref2)
        self.phoenix.add_event_ref(eventref3)
        self.ref_obj.add_event_ref(eventref4)
        self.ref_obj.add_event_ref(eventref5)
        self.phoenix.replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class LdsordCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest):
    def setUp(self):
        self.phoenix = LdsOrd()
        self.phoenix.set_temple("London, England")
        self.titanic = LdsOrd(self.phoenix)
        self.ref_obj = LdsOrd(self.phoenix)

    def test_type_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_type(LdsOrd.CONFIRMATION)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_date_equivalence(self):
        date = Date()
        date.set_yr_mon_day(1999, 12, 5)
        self.titanic.set_date_object(date)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_temple_equivalence(self):
        self.titanic.set_temple("Baton Rouge, Louisiana")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_status_equivalence(self):
        self.titanic.set_status(LdsOrd.STATUS_CLEARED)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_famc_equivalence(self):
        self.titanic.set_family_handle("F1")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)


class LdsordBaseCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = LdsOrdBase()
        self.titanic = LdsOrdBase()
        self.ref_list = LdsOrdBase()
        ldsord = LdsOrd()
        ldsord.set_temple("London, England")
        self.phoenix.add_lds_ord(ldsord)

    def test_identical(self):
        ldsord = LdsOrd()
        ldsord.set_temple("London, England")
        self.titanic.add_lds_ord(ldsord)
        self.ref_list.add_lds_ord(ldsord)
        self.phoenix._merge_lds_ord_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_equal(self):
        ldsord = LdsOrd()
        ldsord.set_temple("London, England")
        ldsord.set_privacy(True)
        self.titanic.add_lds_ord(ldsord)
        self.ref_list.add_lds_ord(ldsord)
        self.phoenix._merge_lds_ord_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_different(self):
        ldsord = LdsOrd()
        ldsord.set_temple("Baton Rouge, Louisiana")
        self.titanic.add_lds_ord(ldsord)
        self.ref_list = LdsOrdBase(self.phoenix)
        self.ref_list.add_lds_ord(ldsord)
        self.phoenix._merge_lds_ord_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class MediaBaseCheck(unittest.TestCase):
    def test_incoming_crops_merge_without_mutating_the_donor(self) -> None:
        """Merge duplicate incoming crops with their evidence in encounter order."""
        first, second = MediaRef(), MediaRef()
        first.ref = second.ref = MediaHandle("shared")
        first.add_citation(CitationHandle("one"))
        second.add_citation(CitationHandle("two"))
        second.set_privacy(True)
        receiver, donor = MediaBase(), MediaBase()
        donor.set_media_list([first, second])
        receiver._merge_media_list(donor)
        (merged,) = receiver.get_media_list()
        self.assertEqual(merged.get_citation_list(), ["one", "two"])
        self.assertTrue(merged.get_privacy())
        self.assertFalse(first.get_privacy())
        self.assertEqual(first.get_citation_list(), ["one"])

    def test_match_later_region_preserves_sources_and_privacy(self) -> None:
        """Retain different crops and merge metadata with the matching destination."""
        old, new = MediaHandle("old"), MediaHandle("new")
        first, second, moving = MediaRef(), MediaRef(), MediaRef()
        first.ref = second.ref = new
        moving.ref = old
        first.set_rectangle((1, 2, 30, 40))
        second.set_rectangle((2, 3, 70, 80))
        moving.set_rectangle(second.get_rectangle())
        moving.add_citation(CitationHandle("crop evidence"))
        moving.set_privacy(True)
        owner = Source()
        owner.set_media_list([moving, first, second])
        owner.replace_media_references(new, new)
        self.assertEqual(len(owner.get_media_list()), 3)
        owner.replace_media_references(old, new)
        self.assertEqual(owner.get_media_list(), [first, second])
        self.assertFalse(first.get_privacy())
        self.assertTrue(second.get_privacy())
        self.assertEqual(second.get_citation_list(), ["crop evidence"])

    def setUp(self):
        self.phoenix = MediaBase()
        self.titanic = MediaBase()
        self.ref_list = MediaBase()
        mediaref = MediaRef()
        mediaref.set_reference_handle("123456")
        mediaref.set_rectangle("10 10 90 90")
        self.phoenix.add_media_reference(mediaref)

    def test_merge_identical(self):
        mediaref = MediaRef()
        mediaref.set_reference_handle("123456")
        mediaref.set_rectangle("10 10 90 90")
        self.titanic.add_media_reference(mediaref)
        self.ref_list.add_media_reference(mediaref)
        self.phoenix._merge_media_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_merge_equal(self):
        mediaref = MediaRef()
        mediaref.set_reference_handle("123456")
        mediaref.set_rectangle("10 10 90 90")
        mediaref.set_privacy(True)
        self.titanic.add_media_reference(mediaref)
        self.ref_list.add_media_reference(mediaref)
        self.phoenix._merge_media_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_merge_different(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("123456")
        mediaref1.set_rectangle("10 10 90 90")
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("123456")
        mediaref2.set_rectangle("20 10 90 90")
        self.titanic.add_media_reference(mediaref2)
        self.ref_list.add_media_reference(mediaref1)
        self.ref_list.add_media_reference(mediaref2)
        self.phoenix._merge_media_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_absent(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("654321")
        mediaref1.set_rectangle("10 10 90 90")
        self.ref_list.add_media_reference(mediaref1)
        self.phoenix.replace_media_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_identical(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("654321")
        mediaref1.set_rectangle("10 10 90 90")
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("654321")
        mediaref2.set_rectangle("10 10 90 90")
        self.phoenix.add_media_reference(mediaref1)
        self.ref_list.add_media_reference(mediaref2)
        self.phoenix.replace_media_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_equal(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("654321")
        mediaref1.set_rectangle("10 10 90 90")
        mediaref1.set_privacy(True)
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("654321")
        mediaref2.set_rectangle("10 10 90 90")
        mediaref2.set_privacy(True)
        self.phoenix.add_media_reference(mediaref1)
        self.ref_list.add_media_reference(mediaref2)
        self.phoenix.replace_media_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_different(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("654321")
        mediaref1.set_rectangle("20 20 90 90")
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("654321")
        mediaref2.set_rectangle("10 10 90 90")
        mediaref3 = MediaRef()
        mediaref3.set_reference_handle("654321")
        mediaref3.set_rectangle("20 20 90 90")
        self.phoenix.add_media_reference(mediaref1)
        self.ref_list.add_media_reference(mediaref2)
        self.ref_list.add_media_reference(mediaref3)
        self.phoenix.replace_media_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_order_first(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("234567")
        mediaref1.set_rectangle("10 10 90 90")
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("654321")
        mediaref2.set_rectangle("10 10 90 90")
        mediaref3 = MediaRef()
        mediaref3.set_reference_handle("123456")
        mediaref3.set_rectangle("10 10 90 90")
        mediaref4 = MediaRef()
        mediaref4.set_reference_handle("234567")
        mediaref4.set_rectangle("10 10 90 90")
        self.phoenix.add_media_reference(mediaref1)
        self.phoenix.add_media_reference(mediaref2)
        self.ref_list.add_media_reference(mediaref3)
        self.ref_list.add_media_reference(mediaref4)
        self.phoenix.replace_media_references("654321", "123456")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_replace_order_last(self):
        mediaref1 = MediaRef()
        mediaref1.set_reference_handle("234567")
        mediaref1.set_rectangle("10 10 90 90")
        mediaref2 = MediaRef()
        mediaref2.set_reference_handle("654321")
        mediaref2.set_rectangle("10 10 90 90")
        mediaref3 = MediaRef()
        mediaref3.set_reference_handle("234567")
        mediaref3.set_rectangle("10 10 90 90")
        mediaref4 = MediaRef()
        mediaref4.set_reference_handle("654321")
        mediaref4.set_rectangle("10 10 90 90")
        self.phoenix.add_media_reference(mediaref1)
        self.phoenix.add_media_reference(mediaref2)
        self.ref_list.add_media_reference(mediaref3)
        self.ref_list.add_media_reference(mediaref4)
        self.phoenix.replace_media_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class MediaCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    AttrBaseTest,
    NoteBaseTest,
    CitationBaseTest,
):
    def setUp(self):
        self.phoenix = Media()
        self.phoenix.set_path("example.png")
        self.titanic = Media(self.phoenix)
        self.ref_obj = Media(self.phoenix)


class MediaRefCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    AttrBaseTest,
    CitationBaseTest,
    NoteBaseTest,
):
    def setUp(self):
        self.phoenix = MediaRef()
        self.phoenix.set_rectangle("10 10 90 90")
        self.titanic = MediaRef(self.phoenix)
        self.ref_obj = MediaRef(self.phoenix)

    def test_ref_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_reference_handle("123456")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_rect_equivalence(self):
        self.titanic.set_rectangle("20 20 80 80")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)


class NameCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest):
    def setUp(self):
        self.phoenix = Name()
        self.phoenix.set_first_name("Willem")
        surname = Surname()
        surname.set_surname("Oranje")
        self.phoenix.add_surname(surname)
        self.titanic = Name(self.phoenix)
        self.ref_obj = Name(self.phoenix)

    def test_datalist_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_first_name("Maurits")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_date_equivalence(self):
        date = Date()
        date.set_yr_mon_day(1999, 12, 5)
        self.titanic.set_date_object(date)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_surname_equivalence(self):
        surname = Surname()
        surname.set_surname("Nassau")
        self.titanic.add_surname(surname)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)


class NoteCheck(unittest.TestCase, PrivacyBaseTest):
    def setUp(self):
        self.phoenix = Note("hello world")
        self.titanic = Note("hello world")
        self.ref_obj = Note("hello world")

    def test_note_replace_handle_reference(self):
        ptag = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Event/handle/e0000",
            ranges=[0, 3],
        )
        self.phoenix.text.set_tags([ptag])
        rtag = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Event/handle/e0001",
            ranges=[0, 3],
        )
        self.ref_obj.text.set_tags([rtag])
        self.phoenix.replace_handle_reference("Event", "e0000", "e0001")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_note_has_handle_reference(self):
        ptag = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Event/handle/e0000",
            ranges=[0, 3],
        )
        self.phoenix.text.set_tags([ptag])
        self.assertTrue(self.phoenix.has_handle_reference("Event", "e0000"))
        self.assertFalse(self.phoenix.has_handle_reference("Event", "e0001"))

    def test_note_get_referenced_handles(self):
        tag0 = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Event/handle/e0000",
            ranges=[0, 2],
        )
        tag1 = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Person/handle/i0001",
            ranges=[2, 3],
        )
        self.phoenix.text.set_tags([tag0, tag1])
        self.phoenix.add_tag("t1234")
        tag_list = self.phoenix.get_referenced_handles()
        self.assertEqual(
            tag_list,
            [("Event", "e0000"), ("Person", "i0001"), ("Tag", "t1234")],
        )
        self.assertFalse(self.phoenix.has_handle_reference("Event", "e0001"))

    def test_note_remove_handle_references(self):
        ptag = StyledTextTag(
            name=StyledTextTagType.LINK,
            value="gramps://Event/handle/e0000",
            ranges=[0, 3],
        )
        self.phoenix.text.set_tags([ptag])
        self.phoenix.remove_handle_references("Event", ["e0000"])
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class NoteBaseCheck(unittest.TestCase):
    def test_note_handle_dispatch_and_duplicates(self) -> None:
        """Direct and media-owned note handles stay with the correct owner."""
        owner = Citation()
        link = MediaRef()
        owner.add_media_reference(link)
        old, new, other = NoteHandle("old"), NoteHandle("new"), NoteHandle("other")
        owner.set_note_list([old, old, other])
        link.set_note_list([old, other, new])
        self.assertTrue(owner.has_handle_reference("Note", old))
        owner.replace_handle_reference("Note", old, new)
        self.assertEqual(owner.get_note_list(), [new, other])
        self.assertEqual(link.get_note_list(), [other, new])
        owner.replace_note_references(new, new)
        self.assertEqual(owner.get_note_list(), [new, other])
        owner.remove_handle_references("Note", owner.get_note_list())
        self.assertFalse(owner.get_note_list())
        self.assertFalse(link.get_note_list())

    def setUp(self):
        self.phoenix = NoteBase()
        self.titanic = NoteBase()
        note = Note("hello world")
        note.set_handle("123456")
        self.phoenix.add_note(note.get_handle())

    def test_identical(self):
        ref_note_list = NoteBase(self.phoenix)
        self.titanic.add_note(self.phoenix.get_note_list()[0])
        self.phoenix._merge_note_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())

    def test_different(self):
        ref_note_list = NoteBase(self.phoenix)
        note = Note("note other")
        note.set_handle("654321")
        self.titanic.add_note(note.get_handle())
        ref_note_list.add_note(note.get_handle())
        self.phoenix._merge_note_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())

    def test_replace_nonew(self):
        note = Note("note other")
        note.set_handle("654321")
        ref_note_list = NoteBase()
        ref_note_list.add_note(note.get_handle())
        self.phoenix.replace_note_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())

    def test_replace_newpresent(self):
        note = Note("note other")
        note.set_handle("654321")
        note2 = Note("yet another note")
        note2.set_handle("234567")
        self.phoenix.add_note(note2.get_handle())
        self.phoenix.add_note(note.get_handle())
        ref_note_list = NoteBase()
        ref_note_list.add_note(note2.get_handle())
        ref_note_list.add_note(note.get_handle())
        self.phoenix.replace_note_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())

    def test_replace_child(self):
        ref_note_list = NoteBase()
        note = Note("")
        note.set_handle("123456")
        ref_note_list.add_note(note.get_handle())
        self.phoenix.replace_note_references("", "")
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())

    def test_remove_note_references(self):
        note = Note("note other")
        note.set_handle("654321")
        self.phoenix.add_note(note.get_handle())
        self.phoenix.remove_note_references(["123456", "654321"])
        ref_note_list = NoteBase()
        self.assertEqual(self.phoenix.serialize(), ref_note_list.serialize())


class PersonCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    MediaBaseTest,
    AttrBaseTest,
    NoteBaseTest,
    CitationBaseTest,
):
    def setUp(self):
        self.phoenix = Person()
        name = Name()
        name.set_first_name("Adam")
        self.phoenix.set_primary_name(name)
        self.titanic = Person()
        self.titanic.set_primary_name(name)
        self.ref_obj = Person()
        self.ref_obj.set_primary_name(name)

    def test_merge_keeps_identifier_history_and_xml_attribute(self) -> None:
        """Keep prior attributes and record the merged ID under its established name."""
        self.phoenix.set_gramps_id(PersonGrampsID("I0001"))
        self.titanic.set_gramps_id(PersonGrampsID("I0002"))
        previous = Attribute()
        previous.set_type("Merged Record ID")
        previous.set_value("I0003")
        self.phoenix.add_attribute(previous)

        self.phoenix.merge(self.titanic)

        self.assertEqual(self.phoenix.get_gramps_id(), "I0001")
        self.assertCountEqual(
            [
                (item.get_type().xml_str(), item.get_value())
                for item in self.phoenix.get_attribute_list()
            ],
            [
                ("Merged Record ID", "I0003"),
                (glocale.translation.gettext("Merged Gramps ID"), "I0002"),
            ],
        )

    def test_replace_eventhandle_nonew(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("654321")
        self.phoenix.add_event_ref(evtref)
        self.ref_obj.add_event_ref(evtref2)
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_eventhandle_identical(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        evtref3 = EventRef()
        evtref3.set_reference_handle("654321")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.add_event_ref(evtref3)
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref3)
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_eventhandle_equal(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        evtref3 = EventRef()
        evtref3.set_reference_handle("654321")
        evtref3.set_privacy(True)
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.add_event_ref(evtref3)
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref3)
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_eventhandle_different(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        evtref3 = EventRef()
        evtref3.set_reference_handle("654321")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref3)
        self.ref_obj.add_event_ref(evtref2)
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_birth_lower(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("654321")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.birth_ref_index = 2
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.birth_ref_index = 1
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_birth_minusone(self):
        evtref = EventRef()
        evtref.set_reference_handle("654321")
        evtref2 = EventRef()
        evtref2.set_reference_handle("123456")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.birth_ref_index = 1
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.birth_ref_index = -1
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_death_lower(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("654321")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.death_ref_index = 2
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.death_ref_index = 1
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_death_minusone(self):
        evtref = EventRef()
        evtref.set_reference_handle("654321")
        evtref2 = EventRef()
        evtref2.set_reference_handle("123456")
        self.phoenix.add_event_ref(evtref)
        self.phoenix.add_event_ref(evtref2)
        self.phoenix.death_ref_index = 1
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.death_ref_index = -1
        self.phoenix._replace_handle_reference("Event", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_personhandle_nonew(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        self.phoenix.add_person_ref(personref)
        personref2 = PersonRef()
        personref2.set_reference_handle("654321")
        self.ref_obj.add_person_ref(personref2)
        self.phoenix._replace_handle_reference("Person", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_personhandle_identical(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        personref2 = PersonRef()
        personref2.set_reference_handle("234567")
        personref3 = PersonRef()
        personref3.set_reference_handle("654321")
        self.phoenix.add_person_ref(personref)
        self.phoenix.add_person_ref(personref2)
        self.phoenix.add_person_ref(personref3)
        self.ref_obj.add_person_ref(personref2)
        self.ref_obj.add_person_ref(personref3)
        self.phoenix._replace_handle_reference("Person", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_personhandle_equal(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        personref.set_privacy(True)
        personref2 = PersonRef()
        personref2.set_reference_handle("234567")
        personref3 = PersonRef()
        personref3.set_reference_handle("654321")
        personref4 = PersonRef()
        personref4.set_reference_handle("654321")
        personref4.set_privacy(True)
        self.phoenix.add_person_ref(personref)
        self.phoenix.add_person_ref(personref2)
        self.phoenix.add_person_ref(personref3)
        self.ref_obj.add_person_ref(personref2)
        self.ref_obj.add_person_ref(personref4)
        self.phoenix._replace_handle_reference("Person", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_personhandle_different(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        personref2 = PersonRef()
        personref2.set_reference_handle("234567")
        personref3 = PersonRef()
        personref3.set_reference_handle("654321")
        self.phoenix.add_person_ref(personref)
        self.phoenix.add_person_ref(personref2)
        self.ref_obj.add_person_ref(personref3)
        self.ref_obj.add_person_ref(personref2)
        self.phoenix._replace_handle_reference("Person", "123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_primaryname(self):
        name = Name()
        name.set_first_name("Abel")
        self.titanic.set_primary_name(name)
        self.ref_obj.add_alternate_name(name)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_altname(self):
        name = Name()
        name.set_first_name("Abel")
        self.titanic.add_alternate_name(name)
        self.ref_obj.add_alternate_name(name)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_eventref(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        self.titanic.add_event_ref(evtref)
        self.ref_obj.add_event_ref(evtref)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_ldsord(self):
        ldsord = LdsOrd()
        ldsord.set_type(LdsOrd.BAPTISM)
        self.titanic.add_lds_ord(ldsord)
        self.ref_obj.add_lds_ord(ldsord)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_address(self):
        address = Address()
        address.set_city("The Hague")
        self.titanic.add_address(address)
        self.ref_obj.add_address(address)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_person_personref(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        self.titanic.add_person_ref(personref)
        self.ref_obj.add_person_ref(personref)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    # def todo_test_merge_person_aschild(self):
    # pass

    # def todo_test_merge_person_asparent(self):
    # pass

    def test_altname_identical(self):
        name = Name()
        name.set_first_name("Abel")
        name2 = Name()
        name2.set_first_name("Abel")
        self.phoenix.add_alternate_name(name)
        self.titanic.add_alternate_name(name2)
        self.ref_obj.add_alternate_name(name)
        self.phoenix._merge_alternate_names(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_altname_equal(self):
        name = Name()
        name.set_first_name("Abel")
        name2 = Name()
        name2.set_first_name("Abel")
        name2.set_privacy(True)
        self.phoenix.add_alternate_name(name)
        self.titanic.add_alternate_name(name2)
        self.ref_obj.add_alternate_name(name2)
        self.phoenix._merge_alternate_names(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_altname_different(self):
        name = Name()
        name.set_first_name("Abel")
        name2 = Name()
        name2.set_first_name("Cain")
        self.phoenix.add_alternate_name(name)
        self.titanic.add_alternate_name(name2)
        self.ref_obj.add_alternate_name(name)
        self.ref_obj.add_alternate_name(name2)
        self.phoenix._merge_alternate_names(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventrefs_identical(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("123456")
        self.phoenix.add_event_ref(evtref)
        self.titanic.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventrefs_equal(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("123456")
        evtref2.set_privacy(True)
        self.phoenix.add_event_ref(evtref)
        self.titanic.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref2)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventrefs_different(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        self.phoenix.add_event_ref(evtref)
        self.titanic.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref)
        self.ref_obj.add_event_ref(evtref2)
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventrefs_birthref(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        evtref3 = EventRef()
        evtref3.set_reference_handle("123456")
        self.phoenix.add_event_ref(evtref2)
        self.titanic.add_event_ref(evtref)
        self.titanic.birth_ref_index = 0
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref3)
        self.ref_obj.birth_ref_index = 1
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_eventrefs_deathref(self):
        evtref = EventRef()
        evtref.set_reference_handle("123456")
        evtref2 = EventRef()
        evtref2.set_reference_handle("234567")
        evtref3 = EventRef()
        evtref3.set_reference_handle("123456")
        self.phoenix.add_event_ref(evtref2)
        self.titanic.add_event_ref(evtref)
        self.titanic.death_ref_index = 0
        self.ref_obj.add_event_ref(evtref2)
        self.ref_obj.add_event_ref(evtref3)
        self.ref_obj.death_ref_index = 1
        self.phoenix._merge_event_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_personrefs_identical(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        self.phoenix.add_person_ref(personref)
        self.titanic.add_person_ref(personref)
        self.ref_obj.add_person_ref(personref)
        self.phoenix._merge_person_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_personrefs_equal(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        personref2 = PersonRef()
        personref2.set_reference_handle("123456")
        personref2.set_privacy(True)
        self.phoenix.add_person_ref(personref)
        self.titanic.add_person_ref(personref2)
        self.ref_obj.add_person_ref(personref2)
        self.phoenix._merge_person_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_personrefs_different(self):
        personref = PersonRef()
        personref.set_reference_handle("123456")
        personref2 = PersonRef()
        personref2.set_reference_handle("234567")
        self.phoenix.add_person_ref(personref)
        self.titanic.add_person_ref(personref2)
        self.ref_obj.add_person_ref(personref)
        self.ref_obj.add_person_ref(personref2)
        self.phoenix._merge_person_ref_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class PlaceCheck(
    unittest.TestCase,
    PrivacyBaseTest,
    MediaBaseTest,
    UrlBaseTest,
    NoteBaseTest,
    CitationBaseTest,
):
    def setUp(self):
        self.phoenix = Place()
        self.phoenix.set_title("Place 1")
        # __init__ copy has bad side effects, don't use it
        # self.titanic = Place(self.phoenix)
        self.titanic = Place()
        self.titanic.set_title("Place 1")
        # __init__ copy has bad side effects, don't use it
        # self.ref_obj = Place(self.phoenix)
        self.ref_obj = Place()
        self.ref_obj.set_title("Place 1")
        self.amsterdam = PlaceName()
        self.amsterdam.set_value("Amsterdam")
        self.rotterdam = PlaceName()
        self.rotterdam.set_value("Rotterdam")
        self.utrecht = PlaceName()
        self.utrecht.set_value("Utrecht")
        self.leiden = PlaceName()
        self.leiden.set_value("Leiden")

    def test_merge_primary_identical(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.amsterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_primary_different(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.rotterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_both_different(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.utrecht)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.rotterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.titanic.add_alternative_name(self.leiden)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        # Base name shouldn't be in alt_names list
        # self.ref_obj.add_alternative_name(self.amsterdam)
        # alt_names must be in correct order for test to pass
        self.ref_obj.add_alternative_name(self.utrecht)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.ref_obj.add_alternative_name(self.leiden)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_alternative_identical(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.rotterdam)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.amsterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.titanic.add_alternative_name(self.rotterdam)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_alternative_different(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.rotterdam)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.amsterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.titanic.add_alternative_name(self.utrecht)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.ref_obj.add_alternative_name(self.utrecht)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_prialt_identical(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.rotterdam)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.rotterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_prialt2(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.rotterdam)
        self.titanic.set_title("Place 2")
        self.titanic.set_name(self.rotterdam)
        self.titanic.set_type(PlaceType.CITY)
        self.titanic.add_alternative_name(self.amsterdam)
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_empty(self):
        self.phoenix.set_name(self.amsterdam)
        self.phoenix.set_type(PlaceType.CITY)
        self.phoenix.add_alternative_name(self.rotterdam)
        self.titanic.set_title("Place 2")
        # titanic gets empty name
        self.titanic.set_type(PlaceType.CITY)
        self.titanic.add_alternative_name(self.utrecht)
        self.titanic.add_alternative_name(PlaceName())  # empty alt_name
        self.ref_obj.set_name(self.amsterdam)
        self.ref_obj.set_type(PlaceType.CITY)
        self.ref_obj.add_alternative_name(self.rotterdam)
        self.ref_obj.add_alternative_name(self.utrecht)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class RepoCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, UrlBaseTest):
    def setUp(self):
        self.phoenix = Repository()
        self.phoenix.set_name("Repo 1")
        self.phoenix.set_type(RepositoryType.LIBRARY)
        self.titanic = Repository()
        self.titanic.set_name("Repo 1")
        self.titanic.set_type(RepositoryType.LIBRARY)
        self.ref_obj = Repository()
        self.ref_obj.set_name("Repo 1")
        self.ref_obj.set_type(RepositoryType.LIBRARY)

    def test_address(self):
        address = Address()
        address.set_city("Amsterdam")
        self.titanic.add_address(address)
        self.ref_obj.add_address(address)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace(self):
        address = Address()
        address.set_city("Utrecht")
        citation = Citation()
        citation.set_reference_handle("123456")
        address.add_citation(citation.handle)
        self.phoenix.add_address(address)
        address2 = Address()
        address2.set_city("Utrecht")
        citation2 = Citation()
        citation2.set_reference_handle("654321")
        address2.add_citation(citation2.handle)
        self.ref_obj.add_address(address2)
        self.phoenix.replace_citation_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class RepoRefCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest):
    def setUp(self):
        self.phoenix = RepoRef()
        self.phoenix.set_reference_handle("123456")
        self.titanic = RepoRef(self.phoenix)
        self.ref_obj = RepoRef(self.phoenix)

    def test_handle_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_reference_handle("654321")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_callnr_equivalence(self):
        self.titanic.set_call_number("10")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_privacy_equivalence(self):
        self.titanic.set_privacy(True)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), EQUAL)


class SourceCheck(unittest.TestCase, PrivacyBaseTest, NoteBaseTest, MediaBaseTest):
    def test_repeated_relinked_call_numbers_keep_both_notes(self) -> None:
        """Coalesce identical destinations even when the new repository is absent."""
        old, new = RepositoryHandle("old"), RepositoryHandle("new")
        first, second = RepoRef(), RepoRef()
        first.ref = second.ref = old
        first.add_note(NoteHandle("first"))
        second.add_note(NoteHandle("second"))
        second.set_privacy(True)
        source = Source()
        source.set_reporef_list([first, second])
        source.replace_repo_references(old, new)
        (merged,) = source.get_reporef_list()
        self.assertEqual(merged.ref, new)
        self.assertTrue(merged.get_privacy())
        self.assertEqual(merged.get_note_list(), ["first", "second"])

    def test_repository_call_numbers_survive_relink(self) -> None:
        """Do not collapse distinct call numbers or drop private link notes."""
        source = Source()
        old, new = RepositoryHandle("former"), RepositoryHandle("current")
        for handle, code in ((new, "001"), (new, "002"), (old, "002"), (old, "003")):
            link = RepoRef()
            link.ref = handle
            link.set_call_number(code)
            source.add_repo_reference(link)
        source.reporef_list[2].add_note(NoteHandle("shelf"))
        source.reporef_list[2].set_privacy(True)
        source.replace_repo_references(new, new)
        self.assertEqual(len(source.reporef_list), 4)
        source.replace_handle_reference("Repository", old, new)
        self.assertEqual(
            [link.get_call_number() for link in source.reporef_list],
            ["001", "002", "003"],
        )
        self.assertTrue(source.reporef_list[1].get_privacy())
        self.assertEqual(source.reporef_list[1].get_note_list(), ["shelf"])
        self.assertTrue(all(link.ref == new for link in source.reporef_list))

    def setUp(self):
        self.phoenix = Source()
        self.phoenix.set_title("Source 1")
        self.titanic = Source()
        self.titanic.set_title("Source 1")
        self.ref_obj = Source()
        self.ref_obj.set_title("Source 1")

    # def todo_test_replace(self):
    # pass

    def test_merge_datamap(self):
        attr1 = SrcAttribute()
        attr1.set_type("A")
        attr1.set_value("a")
        attr2 = SrcAttribute()
        attr2.set_type("B")
        attr2.set_value("b")
        attr3 = SrcAttribute()
        attr3.set_type("B")
        attr3.set_value("bb")
        attr4 = SrcAttribute()
        attr4.set_type("C")
        attr4.set_value("c")
        self.phoenix.set_attribute_list([attr1, attr2])
        self.titanic.set_attribute_list([attr3, attr4])
        self.ref_obj.set_attribute_list([attr1, attr2, attr3, attr4])
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_reporef(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        self.titanic.add_repo_reference(reporef)
        self.ref_obj.add_repo_reference(reporef)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_reporef_identical(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        self.phoenix.add_repo_reference(reporef)
        self.titanic.add_repo_reference(reporef)
        self.ref_obj.add_repo_reference(reporef)
        self.phoenix._merge_reporef_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_reporef_equal(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("123456")
        reporef2.set_privacy(True)
        self.phoenix.add_repo_reference(reporef)
        self.titanic.add_repo_reference(reporef2)
        self.ref_obj.add_repo_reference(reporef2)
        self.phoenix._merge_reporef_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_reporef_different(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("234567")
        self.phoenix.add_repo_reference(reporef)
        self.titanic.add_repo_reference(reporef2)
        self.ref_obj.add_repo_reference(reporef)
        self.ref_obj.add_repo_reference(reporef2)
        self.phoenix._merge_reporef_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_reporef_nonew(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("654321")
        self.phoenix.add_repo_reference(reporef)
        self.ref_obj.add_repo_reference(reporef2)
        self.phoenix.replace_repo_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_reporef_identical(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("234567")
        reporef3 = RepoRef()
        reporef3.set_reference_handle("654321")
        self.phoenix.add_repo_reference(reporef)
        self.phoenix.add_repo_reference(reporef2)
        self.phoenix.add_repo_reference(reporef3)
        self.ref_obj.add_repo_reference(reporef2)
        self.ref_obj.add_repo_reference(reporef3)
        self.phoenix.replace_repo_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_reporef_equal(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("234567")
        reporef3 = RepoRef()
        reporef3.set_reference_handle("654321")
        reporef3.set_privacy(True)
        self.phoenix.add_repo_reference(reporef)
        self.phoenix.add_repo_reference(reporef2)
        self.phoenix.add_repo_reference(reporef3)
        self.ref_obj.add_repo_reference(reporef2)
        self.ref_obj.add_repo_reference(reporef3)
        self.phoenix.replace_repo_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_replace_reporef_different(self):
        reporef = RepoRef()
        reporef.set_reference_handle("123456")
        reporef2 = RepoRef()
        reporef2.set_reference_handle("234567")
        reporef3 = RepoRef()
        reporef3.set_reference_handle("654321")
        reporef3.set_call_number("100")
        reporef4 = RepoRef()
        reporef4.set_reference_handle("654321")
        self.phoenix.add_repo_reference(reporef)
        self.phoenix.add_repo_reference(reporef2)
        self.phoenix.add_repo_reference(reporef3)
        self.ref_obj.add_repo_reference(reporef4)
        self.ref_obj.add_repo_reference(reporef2)
        self.ref_obj.add_repo_reference(reporef3)
        self.phoenix.replace_repo_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class CitationBaseCheck(unittest.TestCase):
    def test_shared_citation_contexts_and_cycles(self) -> None:
        """Visit a shared child twice without following a cycle back into its parent."""
        owner, shared = CitationBase(), CitationBase()
        original, updated = CitationHandle("original"), CitationHandle("updated")
        shared.add_citation(original)
        with (
            patch.object(
                owner, "get_citation_child_list", return_value=[shared, shared]
            ),
            patch.object(shared, "get_citation_child_list", return_value=[owner]),
        ):
            self.assertEqual(owner.get_all_citation_lists(), [original, original])
            owner.replace_citation_references(original, updated)
            self.assertFalse(owner.has_citation_reference(original))
            self.assertEqual(owner.get_all_citation_lists(), [updated, updated])
            owner.remove_citation_references(shared.get_citation_list())
            self.assertFalse(owner.get_all_citation_lists())

    def test_nested_reads_never_promote_evidence(self) -> None:
        """Repeated searches cannot make name and region citations direct links."""
        person = Person()
        direct = CitationHandle("direct")
        detail = CitationHandle("detail")
        person.add_citation(direct)
        person.get_primary_name().add_citation(detail)
        region = MediaRef()
        region.add_citation(direct)
        attribute = Attribute()
        attribute.add_citation(detail)
        region.add_attribute(attribute)
        person.add_media_reference(region)
        for _ in range(3):
            snapshot = person.get_all_citation_lists()
            self.assertEqual(snapshot, [direct, detail, direct, detail])
            snapshot.clear()
            self.assertEqual(person.get_citation_list(), [direct])
            self.assertEqual(attribute.get_citation_list(), [detail])
        person.remove_citation_references(person.get_citation_list())
        self.assertEqual(person.get_all_citation_lists(), [detail, detail])

    def test_indirect_citations_and_repeated_old_links(self) -> None:
        """Search, replace and remove nested links without retaining stale IDs."""
        source = Source()
        old, new, other = (
            CitationHandle("old"),
            CitationHandle("new"),
            CitationHandle("other"),
        )
        first, last = MediaRef(), MediaRef()
        first.set_citation_list([old, other, old])
        last.set_citation_list([old, other, new])
        source.set_media_list([first, last])
        self.assertTrue(source.has_handle_reference("Citation", old))
        source.replace_handle_reference("Citation", old, new)
        self.assertEqual(first.get_citation_list(), [new, other])
        self.assertEqual(last.get_citation_list(), [other, new])
        first.replace_citation_references(new, new)
        self.assertEqual(first.get_citation_list(), [new, other])
        source.remove_handle_references("Citation", iter([new, other]))
        self.assertFalse(source.has_handle_reference("Citation", new))
        self.assertFalse(last.get_citation_list())

    def setUp(self):
        self.phoenix = CitationBase()
        citation = Citation()
        citation.set_reference_handle("123456")
        self.phoenix.add_citation(citation.handle)
        self.titanic = CitationBase()
        self.obj_list = CitationBase()

    def test_replace_nonew(self):
        citation = Citation()
        citation.set_reference_handle("654321")
        self.obj_list.add_citation(citation.handle)
        self.phoenix.replace_citation_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.obj_list.serialize())

    def test_replace_newpresent(self):
        citation = Citation()
        citation.set_reference_handle("654321")
        citation.set_page("p.10")
        citation2 = Citation()
        citation2.set_reference_handle("234567")
        self.phoenix.add_citation(citation.handle)
        self.phoenix.add_citation(citation2.handle)
        self.obj_list.add_citation(citation2.handle)
        self.obj_list.add_citation(citation.handle)
        self.phoenix.replace_citation_references("123456", "654321")
        self.assertEqual(self.phoenix.serialize(), self.obj_list.serialize())

    # def todo_test_replace_child(self):
    # pass

    def test_merge_identical(self):
        citation = Citation()
        citation.set_reference_handle("123456")
        self.titanic.add_citation(citation.handle)
        self.obj_list.add_citation(citation.handle)
        self.phoenix._merge_citation_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.obj_list.serialize())

    def test_merge_different(self):
        citation = Citation()
        citation.set_reference_handle("234567")
        citation2 = Citation()
        citation2.set_reference_handle("123456")
        self.titanic.add_citation(citation.handle)
        self.obj_list.add_citation(citation2.handle)
        self.obj_list.add_citation(citation.handle)
        self.phoenix._merge_citation_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.obj_list.serialize())


class CitationCheck(unittest.TestCase, PrivacyBaseTest, MediaBaseTest, NoteBaseTest):
    def setUp(self):
        self.phoenix = Citation()
        self.phoenix.set_reference_handle("123456")
        self.phoenix.set_page("p.10")
        self.titanic = Citation()
        self.titanic.set_reference_handle("123456")
        self.titanic.set_page("p.10")
        self.ref_obj = Citation()
        self.ref_obj.set_reference_handle("123456")
        self.ref_obj.set_page("p.10")

    def test_merge_confidence(self):
        known_values = (
            (0, 0, 0),
            (0, 1, 0),
            (0, 2, 0),
            (0, 3, 0),
            (0, 4, 0),
            (1, 0, 0),
            (1, 1, 1),
            (1, 2, 1),
            (1, 3, 1),
            (1, 4, 4),
            (2, 0, 0),
            (2, 1, 1),
            (2, 2, 2),
            (2, 3, 3),
            (2, 4, 4),
            (3, 0, 0),
            (3, 1, 1),
            (3, 2, 3),
            (3, 3, 3),
            (3, 4, 4),
            (4, 0, 0),
            (4, 1, 4),
            (4, 2, 4),
            (4, 3, 4),
            (4, 4, 4),
        )
        for val1, val2, val_merge in known_values:
            self.phoenix.set_confidence_level(val1)
            self.titanic.set_confidence_level(val2)
            self.ref_obj.set_confidence_level(val_merge)
            self.phoenix.merge(self.titanic)
            self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())

    def test_merge_datamap(self):
        attr1 = SrcAttribute()
        attr1.set_type("A")
        attr1.set_value("a")
        attr2 = SrcAttribute()
        attr2.set_type("B")
        attr2.set_value("b")
        attr3 = SrcAttribute()
        attr3.set_type("B")
        attr3.set_value("bb")
        attr4 = SrcAttribute()
        attr4.set_type("C")
        attr4.set_value("c")
        self.phoenix.set_attribute_list([attr1, attr2])
        self.titanic.set_attribute_list([attr3, attr4])
        self.ref_obj.set_attribute_list([attr1, attr2, attr3, attr4])
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


class SurnameCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = Surname()
        self.phoenix.set_prefix("van")
        self.titanic = Surname(self.phoenix)

    def test_datalist_equivalence(self):
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), IDENTICAL)
        self.titanic.set_prefix("von")
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    def test_primary_equivalence(self):
        self.titanic.set_primary(False)
        self.assertEqual(self.phoenix.is_equivalent(self.titanic), DIFFERENT)

    # A Surname can never be EQUAL to another Surname.

    # There is no merge method to check.


class SurnameBaseCheck(unittest.TestCase):
    def setUp(self):
        self.phoenix = SurnameBase()
        surname = Surname()
        surname.set_surname("Oranje")
        self.phoenix.add_surname(surname)
        self.titanic = SurnameBase()
        self.ref_list = SurnameBase()

    def test_identical(self):
        surname = Surname()
        surname.set_surname("Oranje")
        self.ref_list.add_surname(surname)
        self.titanic.add_surname(surname)
        self.phoenix._merge_surname_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_different(self):
        surname = Surname()
        surname.set_surname("Biesterfelt")
        self.titanic.add_surname(surname)
        self.ref_list = SurnameBase(self.phoenix)
        self.ref_list.add_surname(surname)
        self.phoenix._merge_surname_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class TagBaseCheck(unittest.TestCase):
    def test_tag_replacement_keeps_order_and_live_list(self) -> None:
        """Preserve the existing destination and remove all stale references."""
        person = Person()
        old, new, other = TagHandle("old"), TagHandle("new"), TagHandle("other")
        tags = [old, other, old, new]
        person.set_tag_list(tags)
        person.replace_tag_references(old, old)
        self.assertEqual(tags, [old, other, old, new])
        person.replace_handle_reference("Tag", old, new)
        self.assertEqual(tags, [other, new])
        person.remove_handle_references("Tag", tags)
        self.assertFalse(person.get_tag_list())

    def setUp(self):
        self.phoenix = TagBase()
        tag_handle = "123456"
        self.phoenix.add_tag(tag_handle)
        self.titanic = TagBase()

    def test_identical(self):
        self.ref_list = TagBase(self.phoenix)
        self.titanic.add_tag(self.phoenix.get_tag_list()[0])
        self.phoenix._merge_tag_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())

    def test_different(self):
        self.titanic.set_tag_list([])
        tag_handle = "654321"
        self.titanic.add_tag(tag_handle)
        self.ref_list = TagBase(self.phoenix)
        self.ref_list.add_tag(tag_handle)
        self.phoenix._merge_tag_list(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_list.serialize())


class DNAMatchCheck(
    unittest.TestCase, PrivacyBaseTest, NoteBaseTest, CitationBaseTest, MediaBaseTest
):
    def setUp(self):
        self.phoenix = DNAMatch()
        self.phoenix.set_subject_test_handle("aaa")
        self.phoenix.set_match_test_handle("bbb")
        self.titanic = DNAMatch()
        self.titanic.set_subject_test_handle("aaa")
        self.titanic.set_match_test_handle("bbb")
        self.ref_obj = DNAMatch()
        self.ref_obj.set_subject_test_handle("aaa")
        self.ref_obj.set_match_test_handle("bbb")

    def test_merge_shared_ancestor_identical(self):
        sa = SharedAncestor()
        sa.set_person_handle("ppp")
        self.phoenix.add_shared_ancestor(sa)
        self.titanic.add_shared_ancestor(SharedAncestor(sa))
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_shared_ancestor_list()), 1)

    def test_merge_shared_ancestor_different(self):
        sa1 = SharedAncestor()
        sa1.set_person_handle("ppp")
        sa2 = SharedAncestor()
        sa2.set_person_handle("qqq")
        self.phoenix.add_shared_ancestor(sa1)
        self.titanic.add_shared_ancestor(sa2)
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_shared_ancestor_list()), 2)

    def test_merge_predicted_relationship_identical(self):
        rel = PredictedRelationship()
        rel.set_description("Second cousins")
        self.phoenix.add_predicted_relationship(rel)
        self.titanic.add_predicted_relationship(PredictedRelationship(rel))
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_predicted_relationship_list()), 1)

    def test_merge_predicted_relationship_different(self):
        rel1 = PredictedRelationship()
        rel1.set_description("Second cousins")
        rel2 = PredictedRelationship()
        rel2.set_description("Third cousins")
        self.phoenix.add_predicted_relationship(rel1)
        self.titanic.add_predicted_relationship(rel2)
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_predicted_relationship_list()), 2)

    def test_merge_segment_identical(self):
        seg = DNASegment()
        seg.set_chromosome("7")
        self.phoenix.add_segment(seg)
        self.titanic.add_segment(DNASegment(seg))
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_segment_list()), 1)

    def test_merge_segment_different(self):
        seg1 = DNASegment()
        seg1.set_chromosome("7")
        seg2 = DNASegment()
        seg2.set_chromosome("12")
        self.phoenix.add_segment(seg1)
        self.titanic.add_segment(seg2)
        self.phoenix.merge(self.titanic)
        self.assertEqual(len(self.phoenix.get_segment_list()), 2)

    def test_has_handle_reference_person(self):
        sa = SharedAncestor()
        sa.set_person_handle("ppp")
        self.phoenix.add_shared_ancestor(sa)
        self.assertTrue(self.phoenix._has_handle_reference("Person", "ppp"))
        self.assertFalse(self.phoenix._has_handle_reference("Person", "qqq"))

    def test_remove_handle_references_person(self):
        sa = SharedAncestor()
        sa.set_person_handle("ppp")
        self.phoenix.add_shared_ancestor(sa)
        self.phoenix._remove_handle_references("Person", ["ppp"])
        self.assertIsNone(
            self.phoenix.get_shared_ancestor_list()[0].get_person_handle()
        )

    def test_replace_handle_reference_person(self):
        sa = SharedAncestor()
        sa.set_person_handle("ppp")
        self.phoenix.add_shared_ancestor(sa)
        self.phoenix._replace_handle_reference("Person", "ppp", "qqq")
        self.assertEqual(
            self.phoenix.get_shared_ancestor_list()[0].get_person_handle(), "qqq"
        )

    def test_merge_attribute(self):
        attr = DNAAttribute()
        attr.set_type(DNAAttributeType())
        attr.set_value("13")
        self.titanic.add_attribute(attr)
        self.ref_obj.add_attribute(attr)
        self.phoenix.merge(self.titanic)
        self.assertEqual(self.phoenix.serialize(), self.ref_obj.serialize())


if __name__ == "__main__":
    unittest.main()
