"""How an operation says no."""

from enum import StrEnum
from typing import Any


class Code(StrEnum):
    """Why an operation was refused."""

    NO_SUCH_THREAD = "NO_SUCH_THREAD"
    OUTSIDE_THREAD = "OUTSIDE_THREAD"
    INDEX_UNREADABLE = "INDEX_UNREADABLE"
    UNREPRESENTABLE = "UNREPRESENTABLE"
    README_UNREADABLE = "README_UNREADABLE"
    PLACE_UNKNOWN = "PLACE_UNKNOWN"
    NO_SUCH_ENTRY = "NO_SUCH_ENTRY"
    LABEL_CONFLICT = "LABEL_CONFLICT"
    STATE_UNKNOWN = "STATE_UNKNOWN"
    ANCHOR_IN_OTHER_TIER = "ANCHOR_IN_OTHER_TIER"
    ANCHOR_IS_MOVING = "ANCHOR_IS_MOVING"
    TIERS_DIFFER = "TIERS_DIFFER"
    ABOUT_EMPTY = "ABOUT_EMPTY"
    ABOUT_TOO_LONG = "ABOUT_TOO_LONG"
    ABOUT_UNREPRESENTABLE = "ABOUT_UNREPRESENTABLE"
    RECENTLY_EMPTY = "RECENTLY_EMPTY"
    TOO_MANY_ITEMS = "TOO_MANY_ITEMS"
    ITEM_EMPTY = "ITEM_EMPTY"
    ITEM_HAS_LINE_BREAK = "ITEM_HAS_LINE_BREAK"
    DESCRIPTION_TOO_LONG = "DESCRIPTION_TOO_LONG"
    WHEN_EMPTY = "WHEN_EMPTY"
    WHEN_TOO_LONG = "WHEN_TOO_LONG"
    NOT_STARRED = "NOT_STARRED"
    NOT_RETIRED = "NOT_RETIRED"
    NOT_RETIRABLE = "NOT_RETIRABLE"
    WRONG_FOLDER = "WRONG_FOLDER"
    MISSING = "MISSING"
    EXISTS = "EXISTS"
    ALREADY_INDEXED = "ALREADY_INDEXED"
    NOT_MOVABLE = "NOT_MOVABLE"
    BODY_EMPTY = "BODY_EMPTY"
    STALE = "STALE"
    INTO_ITSELF = "INTO_ITSELF"
    LINK_REQUIRED = "LINK_REQUIRED"
    IDS_REQUIRED = "IDS_REQUIRED"
    DUPLICATE_ID = "DUPLICATE_ID"


class ThreadRefused(Exception):
    """An operation that was refused. `details` says what the caller needs to fix it."""

    def __init__(self, code: Code, **details: Any):
        super().__init__(f"{code}: {details}" if details else str(code))
        self.code = code
        self.details = details
