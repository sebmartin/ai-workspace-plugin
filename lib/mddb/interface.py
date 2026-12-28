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

    `merged` says the change was combined with another one. It is there for
    storage that merges, and is False where nothing does.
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
    """What `grep` found. The output mode fills one of the first three."""

    keys: list[str]
    lines: list[GrepLine]
    counts: dict[str, int]  # matching lines in each document
    more: bool  # the limit left results out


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
    binary. Carriage returns right before a `\n` are part of that line's ending,
    however many there are, so a document holding `\r\r\n` is ordinary text.

    `edit`, `insert` and `replace` change text. A binary document is `BINARY`
    to them. The line endings and byte order mark of the document are kept,
    and either ending in the text a caller sends, a `pattern` aside, stands for a line ending.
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
    def write(
        self,
        key: str,
        content: str | bytes,
        version: str | None = None,
        fields: Mapping[str, Any] | None = None,
    ) -> Written:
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

        `fields` are put above the text as its frontmatter block, leaving out
        those that are `None`. With bytes they raise `ValueError`.
        """

    @abstractmethod
    def edit(
        self, key: str, old: str, new: str, version: str, replace_all: bool = False
    ) -> Written:
        """Put `new` in place of the text `old`.

        `old` is plain text and can span lines. It is `NO_MATCH` if it is empty
        or isn't there, and `NOT_UNIQUE` if it is there more than once, unless
        `replace_all` asks for every occurrence.
        """

    @abstractmethod
    def insert(self, key: str, content: str, at: int | None = None, *, version: str) -> Written:
        """Add `content` as lines of its own after the first `at` lines.

        0 is the start and None the end. Anything below 0 or past the last line
        is `OUT_OF_RANGE`. A line ending is added where one is needed to keep
        `content` apart from the lines around it.
        """

    @abstractmethod
    def replace(self, key: str, pattern: str, replacement: str, version: str) -> Replaced:
        r"""Replace every match of a regular expression.

        `pattern` is a Python `re` pattern in which `^` and `$` match at every
        line, and `replacement` may refer to its groups, as in `\1`. Don't use
        lookaround or backreferences in the pattern.

        No match is `NO_MATCH`. A pattern or replacement that `re` rejects is
        `BAD_PATTERN`. The matching is done before the document is locked, so
        a slow pattern keeps no one else waiting.
        """

    @abstractmethod
    def move(self, key: str, to: str, version: str) -> Written:
        """Give a document another key. Its bytes and version stay the same.

        `STALE` as for `write`. It is `EXISTS` if anything is at `to`, the
        document itself included, and never overwrites. It makes the folders it
        needs. A `to` on another disk is `CROSS_DEVICE`.

        A `key` that is a symlink has the link moved, and what it leads to stays.
        A relative link that would lead elsewhere from `to` raises `ValueError`.
        """

    @abstractmethod
    def delete(self, key: str, version: str) -> None:
        """Remove a document. `STALE` as for `write`.

        A `key` that is a symlink has the link removed, and what it leads to stays.
        """

    @abstractmethod
    def move_prefix(self, prefix: str, to: str) -> None:
        """Move a folder, with everything in it.

        A `prefix` that isn't a folder is `NOT_FOUND`, and a workspace folder
        or one of its `links` folders is `OUTSIDE`. A `to` inside `prefix`
        raises `ValueError`. It is `EXISTS` if anything is at `to`, and
        `CROSS_DEVICE` if `to` is on another disk. It makes the folders it
        needs. A symlink is treated as `move` treats one.

        No versions are checked and nothing is locked. Callers who need to keep
        each other out agree on a document in the folder that stands for it,
        and `hold` that document around the call.

        Windows can't rename a folder while a file in it is open, so there a
        call made while a document in it is read or written can raise
        `PermissionError`.
        """

    @abstractmethod
    def frontmatter(self, key: str, field: str | None = None) -> Frontmatter:
        """The fields of a document, or the one named, if it is there.

        The frontmatter block is the YAML mapping between a first line of `---`
        and the next line of `---`. A document without one has no fields. A
        block that isn't valid YAML is `FRONTMATTER_UNPARSEABLE`, and a binary
        document is `BINARY`.
        """

    @abstractmethod
    def set_frontmatter(self, key: str, fields: Mapping[str, Any], version: str) -> Written:
        """Set fields of a document, and remove those given as `None`.

        A document with no frontmatter block gets one. Only the block is
        rewritten: the rest of the document stays the same, byte for byte, and
        fields not given keep their value, order and quoting. A comment in the
        block, such as one beside a changed field, may be moved or lost.

        `STALE` as for `write`, and `BINARY` for a binary document. It is
        `FRONTMATTER_UNPARSEABLE` for a block that isn't valid YAML, has no
        closing line, or can't be rewritten without changing another field.
        `edit` can repair such a block.
        """

    @abstractmethod
    def glob(self, pattern: str, path: str) -> list[Found]:
        """The documents under `path` whose names match `pattern`, in name order.

        `pattern` is matched against each key from `path` on: `*`, `?` and
        `[...]` match within one part, `**` stands for any number of parts and
        `{a,b}` for either. A `path` that is a document is matched by its name.

        Names starting with a dot and `node_modules` are skipped below `path`.
        Symlinks are not followed, apart from the `links` folders. A `path`
        with neither a document nor a folder is `NOT_FOUND`. Nothing is locked.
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

        `glob` keeps the documents whose name matches it, or whose key from
        `path` on does when it has a `/`. `type` keeps those of a file type,
        such as `py` or `yaml`.

        `files_with_matches` gives keys, `count` the number of matching lines
        in each document, and `content` the lines, with `before` and `after`
        lines of context. `only_matching` gives each match in place of its
        line, without context, and leaves out empty ones. `offset` entries are
        skipped and at most `limit` given. A negative number or an unknown
        `output_mode` raises `ValueError`.

        Documents are skipped as for `glob`, and so are binary ones and any
        that can't be read. A `pattern` that `re` rejects is `BAD_PATTERN`.
        Nothing is locked.
        """


class Storage(Documents):
    """Documents in a place that callers share."""

    @abstractmethod
    def hold(self, *keys: str) -> AbstractContextManager[Documents]:
        """Keep documents locked across several calls.

        The block gets an object with the commands of `Documents`. Through it
        the held documents are read and changed without being locked again, and
        other documents are locked for each call as usual. A change still names
        the version it is based on. After the block the object raises
        `RuntimeError`.

        Each key must name a document, or the call is `NOT_FOUND`. One that is
        moved or deleted while the call waits for it is `STALE`. Calls that
        hold the same documents don't block each other, in whatever order they
        name them.

        Inside the block, use the object for a held document. A call on it
        through this storage waits for the block to end, and so is `BUSY`.
        """
