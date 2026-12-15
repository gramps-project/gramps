#
# Gramps - a GTK+/GNOME based genealogy program
#
# Copyright (C) 2008       Zsolt Foldvari
# Copyright (C) 2013,2024  Doug Blank <doug.blank@gmail.com>
# Copyright (C) 2017,2024  Nick Hall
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

"Handling formatted ('rich text') strings"

# -------------------------------------------------------------------------
#
# Python modules
#
# -------------------------------------------------------------------------
from __future__ import annotations

from collections.abc import Iterable
from copy import copy
from typing import Any

# -------------------------------------------------------------------------
#
# Gramps modules
#
# -------------------------------------------------------------------------
from ..const import GRAMPS_LOCALE as glocale
from .baseobj import BaseObject
from .styledtexttag import StyledTextTag, StyledTextTagData

_ = glocale.translation.gettext

StyledTextData = tuple[str, list[StyledTextTagData]]


# -------------------------------------------------------------------------
#
# StyledText
#
# -------------------------------------------------------------------------
class StyledText(BaseObject):
    """Helper class to enable character based text formatting.

    :py:class:`StyledText` is a wrapper class binding the clear text string and
    it's formatting tags together.

    :py:class:`StyledText` provides several string methods in order to
    manipulate formatted strings, such as :py:meth:`join`, :py:meth:`replace`,
    :py:meth:`split`, and also supports the '+' operation (:py:meth:`__add__`).

    To get the clear text of the :py:class:`StyledText` use the built-in
    :py:func:`str()` function. To get the list of formatting tags use the
    :py:meth:`get_tags` method.

    StyledText supports the *creation* of formatted texts too. This feature
    is intended to replace (or extend) the current report interface.
    To be continued... FIXME

    :ivar string: (str) The clear text part.
    :ivar tags: (list of :py:class:`.StyledTextTag`) Text tags holding
                formatting information for the string.

    .. note::
     1. There is no sanity check of tags in :py:meth:`__init__`, because when a
        :py:class:`StyledText` is displayed it is passed to a
        :py:class:`.StyledTextBuffer`, which in turn will 'eat' all invalid
        tags (including out-of-range tags too).
     2. After string methods the tags can become fragmented. That means the same
        tag may appear more than once in the tag list with different ranges.
        There could be a 'merge_tags' functionality in :py:meth:`__init__`,
        however :py:class:`StyledTextBuffer` will merge them automatically if
        the text is displayed.
     3. Combining or splitting text gives each result independent tag ranges.
    """

    def __init__(self, text: str = "", tags: list[StyledTextTag] | None = None) -> None:
        """Setup initial instance variable values."""
        self._string = text

        self._tags: list[StyledTextTag] = tags or []

    def get_object_state(self) -> dict[str, Any]:
        """
        Get the current object state as a dictionary.

        We override this method to handle the `tags` and `string` properties.
        """
        attr_dict: dict[str, Any] = {"_class": self.__class__.__name__}
        attr_dict["tags"] = self._tags
        attr_dict["string"] = self._string
        return attr_dict

    def set_object_state(self, attr_dict: dict[str, Any]) -> None:
        """
        Set the current object state using information provided in the given
        dictionary.

        We override this method to handle the `tags` and `string` properties.
        """
        self._tags = attr_dict["tags"]
        self._string = attr_dict["string"]

    # special methods

    def __str__(self) -> str:
        """Return only the plain text."""
        return self._string.__str__()

    def __repr__(self) -> str:
        """Represent the underlying string without markup."""
        return self._string.__repr__()

    def _shifted_tags(self, offset: int) -> list[StyledTextTag]:
        """Copy each tag before translating its ranges into a new note."""
        tags = []
        for tag in self._tags:
            shifted = copy(tag)
            shifted.ranges = [
                (start + offset, end + offset) for start, end in tag.ranges
            ]
            tags.append(shifted)
        return tags

    def __add__(self, other: object) -> StyledText:
        """Append text without sharing mutable ranges with either operand."""
        tags = self._shifted_tags(0)
        if isinstance(other, StyledText):
            tags.extend(other._shifted_tags(len(self._string)))
        return self.__class__(self._string + str(other), tags)

    def __eq__(self, other: object) -> bool:
        """Compare the text and ordered formatting, not mutable tag identities."""
        if not isinstance(other, StyledText):
            return NotImplemented
        return (
            self._string == other._string
            and len(self._tags) == len(other._tags)
            and all(
                left.serialize() == right.serialize()
                for left, right in zip(self._tags, other._tags)
            )
        )

    def __lt__(self, other: StyledText) -> bool:
        """Order by visible text."""
        return self._string < other._string

    def __le__(self, other: StyledText) -> bool:
        """Compare visible text independent of formatting."""
        return self._string <= other._string

    def __gt__(self, other: StyledText) -> bool:
        """Compare visible text independent of formatting."""
        return self._string > other._string

    def __ge__(self, other: StyledText) -> bool:
        """Compare visible text independent of formatting."""
        return self._string >= other._string

    def __mod__(self, other: Any) -> StyledText:
        """Implement '%' operation on the class."""

        # This will raise an exception if the formatting operation is invalid
        self._string % other

        result = self.__class__(self._string, self._tags)

        start = 0
        while True:
            idx1 = result.string.find("%", start)
            if idx1 < 0:
                break
            if result.string[idx1 + 1] == "(":
                idx2 = result.string.find(")", idx1 + 3)
                param_name = result.string[idx1 + 2 : idx2]
            else:
                idx2 = idx1
                param_name = None
            end = idx2 + 1
            for end in range(idx2 + 1, len(result.string)):
                if result.string[end] in "diouxXeEfFgGcrs%":
                    break
            if param_name is not None:
                param = other[param_name]
            elif isinstance(other, tuple):
                param = other[0]
                other = other[1:]
            else:
                param = other
            if not isinstance(param, StyledText):
                param_type = "%" + result.string[idx2 + 1 : end + 1]
                param = StyledText(param_type % param)
            parts = result.split(result.string[idx1 : end + 1], 1)
            if len(parts) == 2:
                result = parts[0] + param + parts[1]
            start = end + 1

        return result

    # private methods

    # string methods in alphabetical order:

    def join(self, seq: Iterable[object]) -> StyledText:
        """
        Emulate :py:meth:`__builtin__.str.join` method.

        :param seq: list of strings to join
        :type seq: basestring or :py:class:`StyledText`
        :return: joined strings
        :rtype: :py:class:`StyledText`
        """
        pieces: list[str] = []
        offset = 0
        new_tags: list[StyledTextTag] = []
        for text in seq:
            if pieces:
                new_tags.extend(self._shifted_tags(offset))
                offset += len(self._string)
            if isinstance(text, StyledText):
                new_tags.extend(text._shifted_tags(offset))
            piece = str(text)
            pieces.append(piece)
            offset += len(piece)
        return self.__class__(self._string.join(pieces), new_tags)

    def replace(
        self, old: str | StyledText, new: str | StyledText, count: int = -1
    ) -> StyledText:
        """
        Emulate :py:meth:`__builtin__.str.replace` method.

        :param old: substring to be replaced
        :type old: basestring or :py:class:`StyledText`
        :param new: substring to replace by
        :type new: str or :py:class:`StyledText`
        :param count: if given, only the first count occurrences are replaced
        :type count: int
        :return: copy of the string with replaced substring(s)
        :rtype: :py:class:`StyledText`

        """
        replacement = new if isinstance(new, StyledText) else self.__class__(new)
        return replacement.join(self.split(old, count))

    def split(
        self, sep: str | StyledText | None = None, maxsplit: int = -1
    ) -> list[StyledText]:
        """
        Emulate :py:meth:`__builtin__.str.split` method.

        :param sep: the delimiter string
        :type seq: basestring or :py:class:`StyledText`
        :param maxsplit: if given, at most maxsplit splits are done
        :type maxsplit: int
        :return: a list of the words in the string
        :rtype: list of :py:class:`StyledText`
        """
        # split the clear text first
        delimiter = None if sep is None else str(sep)
        string_list = self._string.split(delimiter, maxsplit)

        # then split the tags too
        cursor = 0
        styledtext_list = []

        for string in string_list:
            start_string = cursor if delimiter else self._string.find(string, cursor)
            end_string = start_string + len(string)
            cursor = end_string + len(delimiter or "")

            new_tags = []

            for tag in self._tags:
                new_tag = StyledTextTag(tag.name, tag.value)
                for start_tag, end_tag in tag.ranges:
                    start = max(start_string, start_tag)
                    end = min(end_string, end_tag)

                    if start < end:
                        new_tag.ranges.append(
                            (start - start_string, end - start_string)
                        )

                if new_tag.ranges:
                    new_tags.append(new_tag)

            styledtext_list.append(self.__class__(string, new_tags))

        return styledtext_list

    # other public methods

    def serialize(self) -> StyledTextData:
        """
        Convert the object to a serialized tuple of data.

        :return: Serialized format of the instance.
        :rtype: tuple
        """
        if self._tags:
            the_tags = [tag.serialize() for tag in self._tags]
            the_tags.sort()
        else:
            the_tags = []

        return (self._string, the_tags)

    @classmethod
    def get_schema(cls) -> dict[str, Any]:
        """
        Returns the JSON Schema for this class.

        :returns: Returns a dict containing the schema.
        :rtype: dict
        """
        return {
            "type": "object",
            "title": _("Styled Text"),
            "properties": {
                "_class": {"enum": [cls.__name__]},
                "string": {"type": "string", "title": _("Text")},
                "tags": {
                    "type": "array",
                    "items": StyledTextTag.get_schema(),
                    "title": _("Styled Text Tags"),
                },
            },
        }

    def unserialize(self, data: StyledTextData) -> StyledText:
        """
        Convert a serialized tuple of data to an object.

        :param data: Serialized format of instance variables.
        :type data: tuple
        """
        text, tags = data
        restored = [StyledTextTag().unserialize(tag) for tag in tags]
        self._string, self._tags = text, restored
        return self

    def get_tags(self) -> list[StyledTextTag]:
        """
        Return the list of formatting tags.

        :return: The formatting tags applied on the text.
        :rtype: list of 0 or more :py:class:`.StyledTextTag` instances.
        """
        return self._tags

    def set_tags(self, tags: list[StyledTextTag]) -> None:
        """
        Set the list of formatting tags.

        :param tags: The formatting tags applied on the text.
        :type tags: list of 0 or more :py:class:`.StyledTextTag` instances.
        """
        self._tags = tags

    def get_string(self) -> str:
        """
        Accessor for the associated string.
        """
        return self._string

    def set_string(self, string: str) -> None:
        """
        Setter for the associated string.
        """
        self._string = string

    tags = property(get_tags, set_tags)
    string = property(get_string, set_string)


if __name__ == "__main__":
    from .styledtexttagtype import StyledTextTagType

    T1 = StyledTextTag(StyledTextTagType(1), "v1", [(0, 2), (2, 4), (4, 6)])
    T2 = StyledTextTag(StyledTextTagType(2), "v2", [(1, 3), (3, 5), (0, 7)])
    T3 = StyledTextTag(StyledTextTagType(0), "v3", [(0, 1)])

    A = StyledText("123X456", [T1])
    B = StyledText("abcXdef", [T2])

    C = StyledText("\n")

    S = "cleartext"

    C = C.join([A, S, B])
    L = C.split()
    C = C.replace("X", StyledText("_", [T3]))
    A = A + B

    print(A)
