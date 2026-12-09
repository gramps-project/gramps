from __future__ import annotations

from typing import Dict
from gramps.gen.fs import lifecycle

FS_INDEX_PEOPLE: Dict[str, str] = {}
FS_INDEX_PLACES: Dict[str, str] = {}

lifecycle.register_mapping(FS_INDEX_PEOPLE)
lifecycle.register_mapping(FS_INDEX_PLACES)
