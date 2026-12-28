"""What callers of mddb see."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal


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

    `merged` is True if the change was combined with someone else's. Storage that
    never merges always gives False.
    """

    version: str
    merged: bool = False


@dataclass(frozen=True, kw_only=True)
class Replaced(Written):
    """The reply to a `replace`."""

    count: int  # matches replaced


@dataclass(frozen=True)
class Frontmatter:
    """The fields at the top of a document, with its version."""

    version: str
    fields: dict[str, Any]


@dataclass(frozen=True)
class Found:
    """A document that `glob` found."""

    key: str
    modified: float | None  # seconds since the epoch


@dataclass(frozen=True)
class GrepLine:
    """A line that `grep` found, or one beside it."""

    key: str
    line: int  # counted from 1
    text: str  # without its line break; the match itself with only_matching
    match: bool  # False for a context line


@dataclass(frozen=True)
class GrepResult:
    """What `grep` found.

    `output_mode` decides which one of `keys`, `lines` and `counts` is filled.
    """

    keys: list[str]
    lines: list[GrepLine]
    counts: dict[str, int]  # matching lines in each document
    more: bool  # whether there were more results than the limit allowed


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

    A document is binary if it has a zero byte near its start or isn't valid
    UTF-8. Any number of carriage returns right before a `\n` are part of that
    line's ending, so a document with `\r\r\n` in it is ordinary text.

    `edit`, `insert` and `replace` change text, and refuse a binary document as
    `BINARY`. They keep the document's line endings and byte order mark. Text sent
    by a caller can use `\n` or `\r\n` for a line ending. The exception is the
    `pattern` of `replace`, which is used exactly as given.
    """

    @abstractmethod
    def read(self, key: str, offset: int = 1, limit: int | None = None) -> Document:
        r"""All or part of a document.

        `offset` is the first line wanted, counted from 1, and `limit` the
        number of lines. An `offset` below 1 or a negative `limit` raises
        `ValueError`. A line ends at `\n` only, and the content has `\n`
        endings whatever the stored ones are, without a byte order mark.

        The version and `total_lines` always describe the whole document, even when
        only part of it is read. For a binary document, the size and version are
        given without content.

        A read never sees part of a change. A key with no document at it, a
        folder included, is `NOT_FOUND`.
        """

    @abstractmethod
    def write(
        self,
        key: str,
        content: str | bytes,
        version: str | None = None,
        fields: Mapping[str, Any] | None = None,
    ) -> Written:
        r"""Replace a document, or create one when no version is given.

        Creating is refused as `EXISTS` if anything is already there. It never
        overwrites, even when two callers create the same document at once. Missing
        folders are created.

        Replacing is refused as `STALE` if the document is no longer at `version`,
        or was moved or deleted. The refusal carries no content, version or message.

        Bytes are stored exactly as given. Text is stored as UTF-8. When it replaces
        a text document, it takes over that document's byte order mark and line
        endings, which are those of its first line. Otherwise it is stored with
        `\n` endings. Text that can't be encoded raises `UnicodeEncodeError` before
        anything is changed.

        `fields` become the frontmatter block above the text. Fields that are `None`
        are left out. Passing `fields` together with bytes raises `ValueError`.
        """

    @abstractmethod
    def edit(
        self, key: str, old: str, new: str, version: str, replace_all: bool = False
    ) -> Written:
        """Replace the text `old` with `new`.

        `old` is plain text and can span several lines. The call is refused as
        `NO_MATCH` if `old` is empty or isn't in the document, and as `NOT_UNIQUE`
        if it is there more than once. With `replace_all`, every occurrence is
        replaced.
        """

    @abstractmethod
    def insert(self, key: str, content: str, at: int | None = None, *, version: str) -> Written:
        """Insert `content` as separate lines after line `at`.

        An `at` of 0 inserts at the start, and None inserts at the end. An `at`
        below 0 or past the last line is refused as `OUT_OF_RANGE`. Line endings are
        added where needed, so that `content` doesn't join the lines around it.
        """

    @abstractmethod
    def replace(self, key: str, pattern: str, replacement: str, version: str) -> Replaced:
        r"""Replace every match of a regular expression.

        `pattern` is a Python `re` pattern in which `^` and `$` match at every
        line, and `replacement` may refer to its groups, as in `\1`. Don't use
        lookaround or backreferences in the pattern.

        The call is refused as `NO_MATCH` if nothing matches, and as `BAD_PATTERN`
        if `re` rejects the pattern or the replacement. The matching is done before
        the document is locked, so a slow pattern doesn't keep other callers waiting.
        """

    @abstractmethod
    def move(self, key: str, to: str, version: str) -> Written:
        """Give a document another key. Its bytes and version stay the same.

        A move never overwrites. It is refused as `EXISTS` if anything is at `to`,
        even the document itself, as `CROSS_DEVICE` if `to` is on another disk, and
        as `STALE` in the same cases as `write`. Missing folders are created.

        If `key` is a symlink, the link is moved and its target stays where it is.
        Moving a relative link to a place where it would lead somewhere else raises
        `ValueError`.
        """

    @abstractmethod
    def delete(self, key: str, version: str) -> None:
        """Delete a document. Refused as `STALE` in the same cases as `write`.

        If `key` is a symlink, the link is deleted and its target stays.
        """

    @abstractmethod
    def move_prefix(self, prefix: str, to: str) -> None:
        """Move a folder, with everything in it.

        The call is refused as:

        - `NOT_FOUND` if `prefix` isn't a folder;
        - `OUTSIDE` if `prefix` is a workspace folder or one of its `links` folders;
        - `EXISTS` if anything is at `to`;
        - `CROSS_DEVICE` if `to` is on another disk.

        A `to` inside `prefix` raises `ValueError`. Missing folders are created. A
        symlink is handled as in `move`.

        No versions are checked and nothing is locked. Callers who need to keep each
        other out should agree on one document in the folder, and `hold` it during
        the move.

        Windows can't rename a folder while a file in it is open. The call can raise
        `PermissionError` there if a document in the folder is being read or written.
        """

    @abstractmethod
    def frontmatter(self, key: str, field: str | None = None) -> Frontmatter:
        """All the frontmatter fields of a document, or only `field` if it is given.

        The frontmatter block is the YAML mapping between a first line of `---` and
        the next line of `---`. The result has no fields if the document has no
        block, or if `field` isn't in it. The call is refused as
        `FRONTMATTER_UNPARSEABLE` if the block isn't valid YAML, and as `BINARY` for
        a binary document.
        """

    @abstractmethod
    def set_frontmatter(self, key: str, fields: Mapping[str, Any], version: str) -> Written:
        """Set frontmatter fields of a document. A field given as `None` is removed.

        A document without a frontmatter block gets one. Only the block is
        rewritten, and the rest of the document stays the same, byte for byte. The
        other fields keep their value, order and quoting. Comments in the block may
        be moved or lost.

        The call is refused as `STALE` in the same cases as `write`, and as `BINARY`
        for a binary document. It is refused as `FRONTMATTER_UNPARSEABLE` if the
        block isn't valid YAML, has no closing line, or can't be rewritten without
        changing another field. Such a block can be repaired with `edit`.
        """

    @abstractmethod
    def glob(self, pattern: str, path: str) -> list[Found]:
        """The documents under `path` whose names match `pattern`, in name order.

        `pattern` is matched against the part of each key that comes after `path`.
        `*`, `?` and `[...]` match within one part of the key, `**` matches any
        number of parts, and `{a,b}` matches `a` or `b`. If `path` is a document,
        `pattern` is matched against its name.

        Below `path`, names that start with a dot and `node_modules` are skipped.
        Symlinks are not followed, except the `links` folders. The call is refused as
        `NOT_FOUND` if there is no document or folder at `path`. Nothing is locked.
        """

    @abstractmethod
    def grep(
        self,
        pattern: str,
        path: str,
        *,
        glob: str | None = None,
        type: str | None = None,
        output_mode: Literal["files_with_matches", "content", "count"] = "files_with_matches",
        before: int = 0,
        after: int = 0,
        ignore_case: bool = False,
        only_matching: bool = False,
        multiline: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> GrepResult:
        r"""Search the documents at and under `path` with a regular expression.

        `pattern` is a Python `re` pattern. Don't use lookaround or
        backreferences in it. It is run on each line, without its line break.
        With `multiline` it is run on the whole text, where `.` matches a line
        break too and `^` and `$` match at every line.

        `glob` limits the search to documents whose name matches it. If it contains
        a `/`, it is matched against the part of the key after `path` instead.
        `type` limits the search to a file type, such as `py` or `yaml`.

        `output_mode` decides what is returned:

        - `files_with_matches` gives the keys of the documents with a match;
        - `count` gives the number of matching lines in each document;
        - `content` gives the matching lines, with `before` and `after` lines of
          context.

        With `only_matching`, `content` gives the matched text and not the whole
        line, without context and without empty matches. The first `offset` results
        are skipped, and at most `limit` are returned. A negative number or an
        unknown `output_mode` raises `ValueError`.

        The search skips the same names as `glob`, and also binary documents and any
        that can't be read. The call is refused as `BAD_PATTERN` if `re` rejects the
        pattern. Nothing is locked.
        """


class Storage(Documents):
    """Documents in a place that callers share."""

    @abstractmethod
    def hold(self, *keys: str) -> AbstractContextManager[Documents]:
        """Keep documents locked across several calls.

        The `with` block gets an object with the commands of `Documents`. That object
        reads and changes the held documents without locking them again. It locks any
        other document for each call, as usual. A change must still name the version
        it is based on. Using the object after the block raises `RuntimeError`.

        The call is refused as `NOT_FOUND` if a key doesn't name a document, and as
        `STALE` if a document is moved or deleted while the call waits for it. Two
        callers can name the same documents in any order without a deadlock.

        Inside the block, always use the object for a held document. Calling this
        storage for it instead would wait for the block to end, and is refused as
        `BUSY`.
        """
