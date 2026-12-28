"""Documents as files on this machine.

A change to an existing document opens it without truncating, locks it, checks
that its name still points to the locked file and that it has the version the
change is based on, and writes in place. A file is never replaced by another:
a lock belongs to the file and not to its name, so callers waiting for the old
file would be let in beside those locking the new one. A write that raises puts
the old bytes back. The cost is that a crash during a write, or a disk that
won't take the old bytes either, can leave a file cut short.

Windows can't rename or delete a file that is open. Locks are in memory there,
so a caller waits for one before it opens the file.
"""

import errno
import os
import re
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext, suppress
from pathlib import Path
from typing import Any, BinaryIO, Literal

from mddb.frontmatter import load, render, update
from mddb.interface import (
    Code,
    Document,
    Documents,
    Found,
    Frontmatter,
    GrepLine,
    GrepResult,
    Refused,
    Replaced,
    Storage,
    Written,
)
from mddb.keys import Workspaces
from mddb.locks import Identity, identity, in_memory, locked, locked_unopened
from mddb.search import grep_text, matches_glob, matches_type, text_at, walk
from mddb.text import Style, decode, encode, lines_of, normalise_newlines, version_of

# What `os.link` fails with where there are no hard links, or no more of them.
_NO_LINK = {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EMLINK}


class _Commands(Documents):
    """Every command. `held` names files this caller has already locked."""

    def __init__(self, places: Workspaces, timeout: float, held: frozenset[Identity] = frozenset()):
        self._places = places
        self._timeout = timeout
        self._held = held

    def read(self, key: str, offset: int = 1, limit: int | None = None) -> Document:
        if offset < 1 or (limit is not None and limit < 0):
            raise ValueError("offset counts from 1, and limit can't be negative")
        data = self._contents(self._path(key))
        version = version_of(data)
        decoded = decode(data)
        if decoded is None:
            return Document(version, len(data), None, None)
        lines = lines_of(decoded[0])
        end = None if limit is None else offset - 1 + limit
        return Document(version, len(data), "".join(lines[offset - 1 : end]), len(lines))

    def write(
        self,
        key: str,
        content: str | bytes,
        version: str | None = None,
        fields: Mapping[str, Any] | None = None,
    ) -> Written:
        if fields is not None:
            if isinstance(content, bytes):
                raise ValueError("fields go above text, not bytes")
            content = render(fields) + content
        if version is None:
            return self._create(key, content)

        def new(data: bytes) -> bytes:
            if isinstance(content, bytes):
                return content
            decoded = decode(data)
            return encode(content, Style() if decoded is None else decoded[1])

        return self._change(key, version, new)

    def edit(
        self, key: str, old: str, new: str, version: str, replace_all: bool = False
    ) -> Written:
        old, new = normalise_newlines(old), normalise_newlines(new)

        def edited(text: str) -> str:
            first = text.find(old) if old else -1
            if first < 0:
                raise Refused(Code.NO_MATCH)
            # Looked for from the next character: two places can overlap.
            if not replace_all and text.find(old, first + 1) >= 0:
                raise Refused(Code.NOT_UNIQUE)
            return text.replace(old, new)

        return self._change_text(key, version, edited)

    def insert(self, key: str, content: str, at: int | None = None, *, version: str) -> Written:
        content = normalise_newlines(content)

        def inserted(text: str) -> str:
            lines = lines_of(text)
            index = len(lines) if at is None else at
            if not 0 <= index <= len(lines):
                raise Refused(Code.OUT_OF_RANGE)
            if not content:
                return text
            head, tail = "".join(lines[:index]), "".join(lines[index:])
            body = content
            if head and not head.endswith("\n"):
                head += "\n"
            if tail and not body.endswith("\n"):
                body += "\n"
            return head + body + tail

        return self._change_text(key, version, inserted)

    def replace(self, key: str, pattern: str, replacement: str, version: str) -> Replaced:
        # Matched before the lock is taken: a pattern that hangs would keep
        # everyone else out. `_change_text` checks the version again.
        try:
            document = self.read(key)
        except Refused as refused:
            if refused.code != Code.NOT_FOUND:
                raise
            raise Refused(Code.STALE) from None
        if document.version != version:
            raise Refused(Code.STALE)
        if document.content is None:
            raise Refused(Code.BINARY)
        compiled = _compile(pattern, re.MULTILINE)
        try:
            text, count = compiled.subn(replacement, document.content)
        except (re.error, IndexError) as error:  # IndexError: an unknown group name
            raise Refused(Code.BAD_PATTERN, str(error)) from None
        if not count:
            raise Refused(Code.NO_MATCH)
        written = self._change_text(key, version, lambda _: text)
        return Replaced(version=written.version, merged=written.merged, count=count)

    def move(self, key: str, to: str, version: str) -> Written:
        source, target = self._entry(key), self._entry(to)
        _check_link_can_move(source, target)
        with self._current(key, version) as (file, _, on_file), self._folders_for(target):
            if not on_file:
                file.close()  # Windows can't rename a file that is open
            _move_document(source, target, self._claimed)
        return Written(version=version)

    def delete(self, key: str, version: str) -> None:
        path = self._entry(key)
        with self._current(key, version) as (file, _, on_file):
            if not on_file:
                file.close()  # Windows can't delete a file that is open
            path.unlink()

    def move_prefix(self, prefix: str, to: str) -> None:
        source, target = self._entry(prefix), self._entry(to)
        if self._places.is_base(source):
            raise Refused(Code.OUTSIDE, prefix)
        if not source.is_dir():
            raise Refused(Code.NOT_FOUND)
        if source in target.parents:
            raise ValueError("a folder can't be moved inside itself")
        # A rename would replace an empty folder.
        if os.path.lexists(target):
            raise Refused(Code.EXISTS)
        _check_link_can_move(source, target)
        with self._folders_for(target), _refusing_renames():
            os.rename(source, target)

    def frontmatter(self, key: str, field: str | None = None) -> Frontmatter:
        data = self._contents(self._path(key))
        if decode(data) is None:
            raise Refused(Code.BINARY)
        fields = load(data)
        if field is not None:
            fields = {field: fields[field]} if field in fields else {}
        return Frontmatter(version_of(data), fields)

    def set_frontmatter(self, key: str, fields: Mapping[str, Any], version: str) -> Written:
        def changed(data: bytes) -> bytes:
            decoded = decode(data)
            if decoded is None:
                raise Refused(Code.BINARY)
            return update(data, fields, decoded[1].newline)

        return self._change(key, version, changed)

    def glob(self, pattern: str, path: str) -> list[Found]:
        found: list[Found] = []
        for key, relative, file in self._walk(path):
            if matches_glob(relative, pattern):
                with suppress(OSError):  # gone since the walk
                    found.append(Found(key, file.stat().st_mtime))
        return found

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
        if output_mode not in ("files_with_matches", "content", "count"):
            raise ValueError(f"unknown output_mode: {output_mode!r}")
        if min(before, after, offset) < 0 or (limit is not None and limit < 0):
            raise ValueError("before, after, offset and limit can't be negative")
        flags = re.IGNORECASE if ignore_case else 0
        if multiline:
            flags |= re.MULTILINE | re.DOTALL
        regex = _compile(pattern, flags)
        end = None if limit is None else offset + limit
        keys: list[str] = []
        lines: list[GrepLine] = []
        counts: dict[str, int] = {}
        for key, relative, file in self._walk(path):
            name = relative.rsplit("/", 1)[-1]
            if glob is not None and not matches_glob(relative if "/" in glob else name, glob):
                continue
            if type is not None and not matches_type(name, type):
                continue
            text = text_at(file)
            if text is None:
                continue
            count, entries = grep_text(
                key,
                text,
                regex,
                multiline=multiline,
                only_matching=only_matching,
                before=before,
                after=after,
            )
            if not count:
                continue
            if output_mode == "content":
                lines += entries
            elif output_mode == "count":
                counts[key] = count
            else:
                keys.append(key)
            # One entry past the limit is enough to know that there are more.
            if end is not None and len(keys) + len(lines) + len(counts) > end:
                break
        more = end is not None and len(keys) + len(lines) + len(counts) > end
        return GrepResult(
            keys[offset:end], lines[offset:end], dict(list(counts.items())[offset:end]), more
        )

    def _walk(self, path: str) -> Iterator[tuple[str, str, Path]]:
        """What `walk` yields, with each key from `path` on as well."""
        self._path(path)  # a held object refuses calls once its block has ended
        base = self._places.normalise(path)
        for key, file in walk(self._places, base):
            relative = key.rsplit("/", 1)[-1] if key == base else key[len(base) + 1 :]
            yield key, relative, file

    def _create(self, key: str, content: str | bytes) -> Written:
        path = self._path(key)
        data = content if isinstance(content, bytes) else encode(content, Style())
        with self._folders_for(path), self._claimed(path) as file:
            _overwrite(file, data)
        return Written(version=version_of(data))

    @contextmanager
    def _claimed(self, path: Path) -> Iterator[BinaryIO]:
        """A new empty document at `path`, locked, or `EXISTS`.

        It is removed again if the block raises.
        """
        with self._locked_new_document(path) as file:
            # Another caller can reach the empty file before it is locked. A read
            # then finds it empty. A caller that keeps the lock until this one
            # is BUSY leaves the file behind: removing it without the lock could
            # lose what that caller writes to it.
            if os.fstat(file.fileno()).st_size or not _still_named(path, file):
                raise Refused(Code.EXISTS)
            try:
                yield file
            except BaseException:
                _discard(path, file)
                raise

    def _path(self, key: str) -> Path:
        return self._places.path(key)

    def _entry(self, key: str) -> Path:
        """The path of the name `key` gives: a symlink there is not followed."""
        self._path(key)  # refuses what `_path` refuses
        return self._places.entry(key)

    def _folders_for(self, path: Path) -> AbstractContextManager[None]:
        """`_folders_for`, never making the folder that a link should lead to.

        A link leads nowhere when its drive isn't mounted. What is made there
        is on the wrong disk, and hidden once the drive is back.
        """
        targets = self._places.link_targets()
        if any(at in targets and not at.exists() for at in (path, *path.parents)):
            raise Refused(Code.NOT_FOUND, "a link leads to a folder that isn't there")
        return _folders_for(path)

    def _locked(self, file: BinaryIO, *, exclusive: bool) -> AbstractContextManager[bool]:
        """Lock a file, unless this caller holds it already."""
        if identity(file) in self._held:
            return nullcontext(False)
        return locked(file, exclusive=exclusive, timeout=self._timeout)

    @contextmanager
    def _locked_document(
        self, path: Path, mode: Literal["rb", "r+b"], *, exclusive: bool
    ) -> Iterator[tuple[BinaryIO, bool]]:
        """Open the document at `path` and lock it.

        Yields the open file and what `_locked` yields. A lock in memory is
        waited for with the file closed, and is `STALE` if `path` names another
        file or none by the time it is had.
        """
        found = _identity_at(path) if in_memory() else None
        if found is None or found in self._held:
            with (
                _open_document(path, mode) as file,
                self._locked(file, exclusive=exclusive) as on_file,
            ):
                yield file, on_file
            return
        with locked_unopened(found, timeout=self._timeout):
            if _identity_at(path) != found:
                raise Refused(Code.STALE)
            with _open_document(path, mode) as file:
                yield file, False

    @contextmanager
    def _locked_new_document(self, path: Path) -> Iterator[BinaryIO]:
        """Create the file at `path`, open it and lock it.

        A lock in memory is waited for with the file closed, so that whoever
        locks it first can move or delete it, and is `EXISTS` if one did.
        """
        with _new_document(path) as file:
            if not in_memory():
                with self._locked(file, exclusive=True):
                    yield file
                return
        try:
            with self._locked_document(path, "r+b", exclusive=True) as (file, _):
                yield file
        except Refused as refused:
            if refused.code not in (Code.STALE, Code.NOT_FOUND):
                raise
            raise Refused(Code.EXISTS) from None

    def _contents(self, path: Path) -> bytes:
        """The bytes of a document, read while no one is writing it."""
        while True:
            try:
                with self._locked_document(path, "rb", exclusive=False) as (file, _):
                    data = file.read()
                    # A move without hard links renames over an empty file it
                    # made to hold the name. Whoever waited for that one holds
                    # no document, so look again.
                    if data or _still_named(path, file):
                        return data
            except Refused as refused:
                # Moved while we waited. Look again at what is there now.
                if refused.code != Code.STALE:
                    raise

    @contextmanager
    def _current(self, key: str, version: str) -> Iterator[tuple[BinaryIO, bytes, bool]]:
        """The document at `version`, locked for a change.

        Yields the open file, its bytes, and what `_locked` yielded.
        """
        path, entry = self._path(key), self._entry(key)
        yielded = False
        try:
            with self._locked_document(path, "r+b", exclusive=True) as (file, on_file):
                data = file.read()
                # The file may have been moved or deleted while we waited for it.
                # By its own name, so a link that went or changed counts too.
                if not _still_named(entry, file) or version_of(data) != version:
                    raise Refused(Code.STALE)
                yielded = True
                yield file, data, on_file
        except Refused as refused:
            # What the caller's own block refuses is not about this document.
            if yielded or refused.code != Code.NOT_FOUND:
                raise
            raise Refused(Code.STALE) from None

    def _change(self, key: str, version: str, new: Callable[[bytes], bytes]) -> Written:
        with self._current(key, version) as (file, data, _):
            changed = new(data)
            try:
                _overwrite(file, changed)
            except BaseException:
                # The old bytes go where they were, so a full disk has room.
                with suppress(OSError):
                    _overwrite(file, data)
                raise
        return Written(version=version_of(changed))

    def _change_text(self, key: str, version: str, new: Callable[[str], str]) -> Written:
        """Change a document's text, keeping the way its bytes are laid out."""

        def changed(data: bytes) -> bytes:
            decoded = decode(data)
            if decoded is None:
                raise Refused(Code.BINARY)
            text, style = decoded
            return encode(new(text), style)

        return self._change(key, version, changed)


class _Held(_Commands):
    """What `hold` gives its block."""

    def __init__(self, places: Workspaces, timeout: float, held: frozenset[Identity]):
        super().__init__(places, timeout, held)
        self._ended = False

    def close(self) -> None:
        """Refuse calls from now on: the locks are about to be released."""
        self._ended = True

    def _path(self, key: str) -> Path:
        if self._ended:
            raise RuntimeError("this hold has ended")
        return super()._path(key)


class LocalFiles(_Commands, Storage):
    """Storage in folders on this machine.

    `workspaces` maps each workspace name to its folder, and `links` names the
    folders at the top of a workspace that may be symlinks to somewhere else.
    """

    def __init__(
        self,
        workspaces: Mapping[str, Path],
        links: Iterable[str] = (),
        *,
        lock_timeout: float = 10.0,
    ):
        super().__init__(Workspaces(workspaces, links), lock_timeout)

    @contextmanager
    def hold(self, *keys: str) -> Iterator[Documents]:
        identities: set[Identity] = set()
        with ExitStack() as stack:
            # One order for every caller, so that two can't each hold what the
            # other is waiting for. By file and not by path: one file can have
            # two paths, as where letter case is ignored.
            paths = [(self._path(key), self._entry(key)) for key in keys]
            for path, entry in sorted(paths, key=lambda pair: _identity_at(pair[0]) or (0, 0)):
                if _identity_at(path) in identities:
                    continue  # locked already, under another name
                document = self._locked_document(path, "r+b", exclusive=True)
                file, on_file = stack.enter_context(document)
                identities.add(identity(file))
                # The file may have been moved or deleted while we waited for it.
                if not _still_named(entry, file):
                    raise Refused(Code.STALE)
                if not on_file:
                    file.close()  # Windows can't rename a file that is open
            held = _Held(self._places, self._timeout, frozenset(identities))
            try:
                yield held
            finally:
                held.close()


def _compile(pattern: str, flags: int) -> re.Pattern[str]:
    """The compiled `pattern`, or `BAD_PATTERN`."""
    try:
        return re.compile(pattern, flags)
    # ValueError is what inline flags that exclude each other raise.
    except (re.error, OverflowError, RecursionError, ValueError) as error:
        raise Refused(Code.BAD_PATTERN, str(error)) from None


def _open_document(path: Path, mode: Literal["rb", "r+b"]) -> BinaryIO:
    """Open the file at `path`, or `NOT_FOUND` if no regular file is there."""
    # Checked first: opening a FIFO would wait for someone to write to it.
    if os.path.isfile(path):
        # It can go between the check and the open.
        with suppress(FileNotFoundError):
            return open(path, mode)
    raise Refused(Code.NOT_FOUND)


def _identity_at(path: Path) -> Identity | None:
    """The identity of the regular file at `path`, or None if there is none."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return (status.st_dev, status.st_ino) if stat.S_ISREG(status.st_mode) else None


def _new_document(path: Path) -> BinaryIO:
    """Create the file at `path` and open it, or `EXISTS` if anything is there."""
    try:
        return open(path, "x+b")
    except FileExistsError:
        raise Refused(Code.EXISTS) from None
    except PermissionError:
        # What Windows raises when a folder is there.
        if os.path.isdir(path):
            raise Refused(Code.EXISTS) from None
        raise


def _check_link_can_move(source: Path, target: Path) -> None:
    """Refuse a move that would leave a relative link leading elsewhere."""
    if not os.path.islink(source):
        return
    if os.path.realpath(target.parent / os.readlink(source)) != os.path.realpath(source):
        raise ValueError("a relative link can't move to where it would lead elsewhere")


def _move_document(
    source: Path, target: Path, claim: Callable[[Path], AbstractContextManager[BinaryIO]]
) -> None:
    """Rename the file at `source` to `target`, which must be free.

    It is linked and then unlinked, because a link can't overwrite a file that
    appears at `target` at the last moment, and a rename can. Where there are no
    links, `claim` takes the name first, so the rename replaces only that.
    """
    # Windows would accept a rename of a file to its own name.
    if source == target:
        raise Refused(Code.EXISTS)
    with _refusing_renames():
        if os.name == "nt":
            os.rename(source, target)  # never overwrites there
            return
        try:
            os.link(source, target, follow_symlinks=not os.path.islink(source))
        except OSError as error:
            if error.errno not in _NO_LINK:
                raise
            with claim(target):
                os.rename(source, target)
            return
        try:
            os.unlink(source)
        except OSError:
            # A network file system can report a failure of what it did. With
            # the old name gone, the new one is the only one left.
            if os.path.lexists(source):
                os.unlink(target)  # one document must not be left under two names
                raise


@contextmanager
def _refusing_renames() -> Iterator[None]:
    """Refuse what the block can't rename or link to where it was asked to."""
    try:
        yield
    except OSError as error:
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise Refused(Code.EXISTS) from None
        if error.errno == errno.EXDEV:
            raise Refused(Code.CROSS_DEVICE) from None
        raise


def _overwrite(file: BinaryIO, data: bytes) -> None:
    """Make `data` the whole of an open file.

    It is written past the file object, which would keep what it couldn't write
    and try again when closed, after the lock is gone.
    """
    descriptor = file.fileno()
    os.lseek(descriptor, 0, os.SEEK_SET)
    left = memoryview(data)
    while left:
        left = left[os.write(descriptor, left) :]
    os.ftruncate(descriptor, len(data))


def _discard(path: Path, file: BinaryIO) -> None:
    """Remove a new document that could not be written, while it is locked.

    It is left if `path` no longer names it: a rename over it can take effect and
    still report a failure, and what is there then may be the only copy. Errors
    are left alone, for the one that stopped the write to be raised.
    """
    ours = False
    with suppress(OSError):  # if it can't be told, leave what is there
        ours = _still_named(path, file)
    # A lock in memory outlasts the file, and Windows can't remove an open one.
    # Any other lock ends when the file is closed.
    if in_memory():
        with suppress(OSError):
            file.close()
    if ours:
        with suppress(OSError):
            path.unlink()


def _still_named(path: Path, file: BinaryIO) -> bool:
    """Whether `path` still names the file that is open."""
    try:
        status = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return os.path.samestat(status, os.fstat(file.fileno()))


@contextmanager
def _folders_for(path: Path) -> Iterator[None]:
    """Make the missing folders above `path`, and remove them if the block raises."""
    missing: list[Path] = []
    folder = path.parent
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    if not folder.is_dir():
        raise Refused(Code.EXISTS, "a document is where a folder is needed")
    made: list[Path] = []
    try:
        for folder in reversed(missing):
            try:
                folder.mkdir()
                made.append(folder)
            except FileExistsError:
                # Another caller made it first, unless it made a document.
                if not folder.is_dir():
                    raise Refused(Code.EXISTS, "a document is where a folder is needed") from None
        yield
    except BaseException:
        for folder in reversed(made):
            with suppress(OSError):  # no longer empty
                folder.rmdir()
        raise
