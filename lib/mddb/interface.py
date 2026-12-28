"""What callers of mddb see."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Document:
    """A document, or part of one, as `read` found it."""

    version: str
    size: int  # bytes on disk
    content: str | None  # None for a binary document
    total_lines: int | None  # None for a binary document


@dataclass(frozen=True, kw_only=True)
class Written:
    """The reply to a change.

    `merged` says the change was combined with another one. It is there for
    storage that merges, and is False where nothing does.
    """

    version: str
    merged: bool = False


class Documents(ABC):
    r"""Named documents that can be read and changed.

    A key is a string with `/` between its parts, starting with the name of a
    workspace. Only documents have keys: a folder is just a prefix, made when
    a document needs it. A key that leads out of its workspace, or names an
    unknown one, is `OUTSIDE`. Two spellings of one path are one key.

    A version stands for the whole document. Callers treat it as opaque. A
    change to an existing document names the version it is based on, and of two
    changes based on one version only one can succeed.

    A refused call raises `Refused` and changes nothing. A call that waits too
    long for another caller is `BUSY`.

    A document with a zero byte near its start, or that is not valid UTF-8, is
    binary. One with a carriage return right before a line ending (`\r\r\n`)
    is treated the same way.
    """

    @abstractmethod
    def read(self, key: str, offset: int = 1, limit: int | None = None) -> Document:
        r"""All or part of a document.

        `offset` is the first line wanted, counted from 1, and `limit` the
        number of lines. An `offset` below 1 or a negative `limit` raises
        `ValueError`. A line ends at `\n` only, and the content has `\n`
        endings whatever the stored ones are, without a byte order mark.

        The version and `total_lines` are those of the whole document, however
        little of it is asked for. A binary document gives its size and version,
        with no content.

        A read never sees part of a change. A key with no document at it, a
        folder included, is `NOT_FOUND`.
        """

    @abstractmethod
    def write(self, key: str, content: str | bytes, version: str | None = None) -> Written:
        r"""Replace a document, or create one when no version is given.

        A create is `EXISTS` if anything is already there, and never
        overwrites, even when two callers create at once. It makes the folders
        it needs.

        A replacement is `STALE` if the document is no longer at `version`,
        which includes having been moved or deleted. The refusal carries no
        content, version or message.

        Bytes are stored as given. Text is stored as UTF-8, in the line endings
        and byte order mark of the document it replaces, or with `\n` endings
        when it is new or replaces a binary document. Text that cannot be
        encoded raises `UnicodeEncodeError` before anything is touched.
        """


class Storage(Documents):
    """Documents in a place that callers share."""
