"""What callers of mddb see."""

from enum import StrEnum


class Code(StrEnum):
    """Why a call was refused."""

    STALE = "STALE"
    EXISTS = "EXISTS"
    NOT_FOUND = "NOT_FOUND"
    BUSY = "BUSY"
    OUTSIDE = "OUTSIDE"
    NO_MATCH = "NO_MATCH"
    NOT_UNIQUE = "NOT_UNIQUE"
    BINARY = "BINARY"
    BAD_PATTERN = "BAD_PATTERN"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    FRONTMATTER_UNPARSEABLE = "FRONTMATTER_UNPARSEABLE"
    CROSS_DEVICE = "CROSS_DEVICE"


class Refused(Exception):
    """A call that was refused. It changed nothing on disk."""

    def __init__(self, code: Code, message: str = ""):
        super().__init__(f"{code}: {message}" if message else str(code))
        self.code = code
        self.message = message
