#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2007  Brian G. Matherly
# Copyright (C) 2010  Jakim Friant
# Copyright (C) 2011       Tim G L Lyons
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
Contain and organize bibliographic information.
"""

# -------------------------------------------------------------------------
#
# Standard python modules
#
# -------------------------------------------------------------------------
import string

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ...lib.citation import Citation as lib_Citation
from ...types import SourceHandle


class Citation:
    """
    Store information about a citation and all of its references.
    """

    def __init__(self) -> None:
        """
        Initialize members.
        """
        self.__src_handle: SourceHandle | None = None
        self.__ref_list: list[tuple[str, lib_Citation]] = []

    def get_source_handle(self) -> SourceHandle | None:
        """
        Provide the handle to the source that this citation is for.

        :return: Source Handle
        :rtype: handle
        """
        return self.__src_handle

    def set_source_handle(self, handle: SourceHandle | None) -> None:
        """
        Set the handle for the source that this citation is for.

        :param handle: Source Handle
        :type handle: handle
        """
        self.__src_handle = handle

    def get_ref_list(self) -> list[tuple[str, lib_Citation]]:
        """
        List all the references to this citation.

        :return: a list of references
        :rtype: list of :class:`~.citation.Citation` objects
        """
        return self.__ref_list

    def add_reference(self, source_ref: lib_Citation) -> str:
        """
        Add a reference to this citation. If a similar reference exists, don't
        add another one.

        :param source_ref: Source Reference
        :type source_ref: :class:`~.citation.Citation`
        :return: The key of the added reference among all the references.
        :rtype: char
        """
        letters = string.ascii_lowercase
        position = len(self.__ref_list) + 1
        digits = []
        while position:
            position, index = divmod(position - 1, len(letters))
            digits.append(letters[index])
        key = "".join(reversed(digits))
        self.__ref_list.append((key, source_ref))
        return key


class Bibliography:
    """
    Store and organize multiple citations into a bibliography.
    """

    MODE_DATE = 2**0
    MODE_PAGE = 2**1
    MODE_CONF = 2**2
    MODE_NOTE = 2**3
    MODE_MEDIA = 2**4
    MODE_ALL = MODE_DATE | MODE_PAGE | MODE_CONF | MODE_NOTE | MODE_MEDIA

    def __init__(self, mode: int = MODE_ALL) -> None:
        """
        A bibliography will store citations (sources) and references to those
        citations (citations). Duplicate entries will not be added. To change
        what is considered duplicate, you can tell the bibliography what source
        ref information you are interested in by passing in the mode.

        Possible modes include:

        - MODE_DATE
        - MODE_PAGE
        - MODE_CONF
        - MODE_NOTE
        - MODE_MEDIA
        - MODE_ALL

        If you only care about pages, set "mode=MODE_PAGE".
        If you only care about dates and pages, set "mode=MODE_DATE|MODE_PAGE".
        If you care about everything, set "mode=MODE_ALL".
        """
        self.__citation_list: list[Citation] = []
        self.__source_index: dict[SourceHandle | None, int] | None = {}
        self.mode = mode

    def add_reference(self, lib_citation: lib_Citation) -> tuple[int, str]:
        """
        Add a reference to a source to this bibliography. If the source already
        exists, don't add it again. If a similar reference exists, don't
        add another one.

        :param lib_citation: Citation object
        :return: A tuple containing the index of the source among all the
                 sources and the key of the reference among all the references.
                 If there is no reference information, the second element will
                 be an empty string.

        .. note::
            Within this file, the name 'citation' is used both for
            gen.lib.Citation, and for _bibliography.Citation. It is not clear
            how best to rename the concepts in this file to avoid the clash,
            so the names have been retained. In this function, lib_citation
            is used for gen.lib.Citation instances, and citation for
            _bibliography.Citation instances. Elsewhere in this file,
            source_ref is used for gen.lib.Citation instances.
        """
        source_handle = lib_citation.get_reference_handle()
        if self.__source_index is not None:
            cindex = self.__source_index.get(source_handle)
        else:
            cindex = next(
                (
                    index
                    for index, item in enumerate(self.__citation_list)
                    if item.get_source_handle() == source_handle
                ),
                None,
            )
        if cindex is None:
            citation = Citation()
            citation.set_source_handle(source_handle)
            cindex = len(self.__citation_list)
            self.__citation_list.append(citation)
            if self.__source_index is not None:
                self.__source_index[source_handle] = cindex
        else:
            citation = self.__citation_list[cindex]

        rkey = ""
        if self.__sref_has_info(lib_citation):
            for key, ref in citation.get_ref_list():
                if self.__srefs_are_equal(ref, lib_citation):
                    # if a reference like this already exists, don't add
                    # another one
                    return (cindex, key)
            rkey = citation.add_reference(lib_citation)

        return (cindex, rkey)

    def get_citation_count(self) -> int:
        """
        Report the number of citations in this bibliography.

        :return: number of citations
        :rtype: int
        """
        return len(self.__citation_list)

    def get_citation_list(self) -> list[Citation]:
        """
        Return the live list; stop indexing once an add-on can reorder it.

        :return: citation list
        :rtype: list of :class:`Citation` objects
        """
        self.__source_index = None
        return self.__citation_list

    def __sref_has_info(self, source_ref: lib_Citation) -> bool:
        """
        Determine if this source_ref has any useful information based on the
        current mode.
        """
        if (self.mode & self.MODE_PAGE) == self.MODE_PAGE:
            if source_ref.get_page() != "":
                return True
        if (self.mode & self.MODE_DATE) == self.MODE_DATE:
            date = source_ref.get_date_object()
            if date is not None and not date.is_empty():
                return True
        if (self.mode & self.MODE_CONF) == self.MODE_CONF:
            confidence = source_ref.get_confidence_level()
            if confidence is not None and confidence != lib_Citation.CONF_NORMAL:
                return True
        if (self.mode & self.MODE_NOTE) == self.MODE_NOTE:
            if len(source_ref.get_note_list()) != 0:
                return True
        if (self.mode & self.MODE_MEDIA) == self.MODE_MEDIA:
            if len(source_ref.get_media_list()) != 0:
                return True
        # Can't find anything interesting.
        return False

    def __srefs_are_equal(
        self, source_ref1: lib_Citation, source_ref2: lib_Citation
    ) -> bool:
        """
        Determine if two source references are equal based on the
        current mode.
        """
        # The criterion for equality (in mode==MODE_ALL) is changed for
        # citations. Previously, it was based on is_equal from SecondaryObject,
        # which does a 'cmp' on the serialised data. (Note that this might not
        # have worked properly for Dates; see comments in Date.is_equal and
        # EditCitation.data_has_changed). The comparison is now made as to
        # whether the two gen.lib.Citations have the same handle (i.e. they are
        # actually the same database objects). It is felt that this better
        # reflects the intent of Citation objects, which can be merged if they
        # are intended to represent the same citation.
        if self.mode == self.MODE_ALL:
            return bool(source_ref1.handle == source_ref2.handle)
        if (self.mode & self.MODE_PAGE) == self.MODE_PAGE:
            if source_ref1.get_page() != source_ref2.get_page():
                return False
        if (self.mode & self.MODE_DATE) == self.MODE_DATE:
            date1 = source_ref1.get_date_object()
            date2 = source_ref2.get_date_object()
            if not date1.is_equal(date2):
                return False
        if (self.mode & self.MODE_CONF) == self.MODE_CONF:
            conf1 = source_ref1.get_confidence_level()
            conf2 = source_ref2.get_confidence_level()
            if conf1 != conf2:
                return False
        if (self.mode & self.MODE_NOTE) == self.MODE_NOTE:
            nl1 = source_ref1.get_note_list()
            nl2 = source_ref2.get_note_list()
            if len(nl1) != len(nl2):
                return False
            for notehandle in nl1:
                if notehandle not in nl2:
                    return False
        if (self.mode & self.MODE_MEDIA) == self.MODE_MEDIA:
            first_media = source_ref1.get_media_list()
            second_media = source_ref2.get_media_list()
            if len(first_media) != len(second_media):
                return False
            for mediahandle in first_media:
                if mediahandle not in second_media:
                    return False
        # Can't find anything different. They must be equal.
        return True
