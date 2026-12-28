"""Documents as files on this machine.

A change to an existing document takes these steps:

1. Open the file without truncating it, and lock it.
2. Check that its name still leads to the locked file, and that the file has the
   version the change is based on.
3. Write the new bytes in place.

The file is never replaced by a new one. A lock belongs to a file and not to its
name, so if the file were replaced, one caller could lock the old file while
another locked the new one, and both would write.

If a write fails, the old bytes are put back. A crash during a write can still
leave the file cut short, and so can a disk that refuses the old bytes too.

Windows can't rename or delete an open file. Locks are in memory there, so a
caller waits for the lock before it opens the file.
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

# The errors `os.link` gives when the file system has no hard links, or when the
# file already has as many as it can have.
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
            # Search again from the next character and not from the end of the first
            # match, because two matches can overlap.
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
        # Do the matching before taking the lock, so that a pattern that hangs
        # doesn't block other callers. `_change_text` then checks the version again,
        # in case the document changed in the meantime.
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
        except (re.error, IndexError) as error:  # an unknown group name is an IndexError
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
        # Check this first, because a rename silently replaces an empty folder.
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
                with suppress(OSError):  # the file was deleted after the walk found it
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
            # Stop one entry past the limit, which is enough to set `more`.
            if end is not None and len(keys) + len(lines) + len(counts) > end:
                break
        more = end is not None and len(keys) + len(lines) + len(counts) > end
        return GrepResult(
            keys[offset:end], lines[offset:end], dict(list(counts.items())[offset:end]), more
        )

    def _walk(self, path: str) -> Iterator[tuple[str, str, Path]]:
        """Yield each document's key, its key relative to `path`, and its file."""
        # Called only for its check. It raises if this is the object from a `hold`
        # block that has already ended.
        self._path(path)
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
        """Create an empty document at `path` and keep it locked for the block.

        Refused as `EXISTS` if something is already there. The document is removed
        again if the block raises.
        """
        with self._locked_new_document(path) as file:
            # Another caller can open the new file before this one has locked it. If
            # that caller wrote to it or moved it, the document is theirs. If they
            # keep the lock until this call gives up as BUSY, the empty file stays,
            # because removing it without the lock could lose what they write.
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
        """The path `key` names. If that is a symlink, the path of the link itself."""
        self._path(key)  # called only for its checks
        return self._places.entry(key)

    def _folders_for(self, path: Path) -> AbstractContextManager[None]:
        """Make the missing folders above `path`, but never the target of a link.

        If a link's target is missing, its drive is probably not mounted. Creating
        the target would put the document on the wrong disk, and mounting the drive
        again would hide it.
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

        Yields the open file, and True if closing the file would release the lock.
        When locks are in memory, this waits for the lock with the file closed. It
        is refused as `STALE` if, once it has the lock, `path` no longer leads to
        the same file.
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

        When locks are in memory, this waits for the lock with the file closed, so
        that a caller who locked the file first can still move or delete it. If one
        did, this is refused as `EXISTS`.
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
        """The bytes of a document, read while nobody is writing to it."""
        while True:
            try:
                with self._locked_document(path, "rb", exclusive=False) as (file, _):
                    data = file.read()
                    # Without hard links, a move first creates an empty file at the
                    # new name and then renames the document over it. If this call
                    # was waiting for that empty file, `path` now leads to the real
                    # document, so read again.
                    if data or _still_named(path, file):
                        return data
            except Refused as refused:
                # The file was moved or deleted while this call waited. Try again
                # with whatever is at `path` now.
                if refused.code != Code.STALE:
                    raise

    @contextmanager
    def _current(self, key: str, version: str) -> Iterator[tuple[BinaryIO, bytes, bool]]:
        """Lock a document for a change, and check that it is still at `version`.

        Yields the open file, its bytes, and True if closing the file would release
        the lock.
        """
        path, entry = self._path(key), self._entry(key)
        yielded = False
        try:
            with self._locked_document(path, "r+b", exclusive=True) as (file, on_file):
                data = file.read()
                # The file may have been moved or deleted while this call waited.
                # `entry` is the link itself if the key names one, so a link that
                # was removed is noticed too.
                if not _still_named(entry, file) or version_of(data) != version:
                    raise Refused(Code.STALE)
                yielded = True
                yield file, data, on_file
        except Refused as refused:
            # A refusal raised inside the caller's `with` block is passed on as it
            # is. Only a failure to open this document becomes STALE.
            if yielded or refused.code != Code.NOT_FOUND:
                raise
            raise Refused(Code.STALE) from None

    def _change(self, key: str, version: str, new: Callable[[bytes], bytes]) -> Written:
        with self._current(key, version) as (file, data, _):
            changed = new(data)
            try:
                _overwrite(file, changed)
            except BaseException:
                # Put the old bytes back. They need no new space, so this normally
                # works even when the disk is full.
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
    """The object that a `hold` block gets."""

    def __init__(self, places: Workspaces, timeout: float, held: frozenset[Identity]):
        super().__init__(places, timeout, held)
        self._ended = False

    def close(self) -> None:
        """Make every later call raise, because the locks are about to be released."""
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
            # Every caller locks in the same order, so two callers can't each hold a
            # file that the other is waiting for. The order is by file identity and
            # not by path, because one file can have two paths, for example on a disk
            # that ignores letter case.
            paths = [(self._path(key), self._entry(key)) for key in keys]
            for path, entry in sorted(paths, key=lambda pair: _identity_at(pair[0]) or (0, 0)):
                if _identity_at(path) in identities:
                    continue  # another key led to the same file, which is now locked
                document = self._locked_document(path, "r+b", exclusive=True)
                file, on_file = stack.enter_context(document)
                identities.add(identity(file))
                # The file may have been moved or deleted while this call waited.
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
    """Compile `pattern`. Refused as `BAD_PATTERN` if `re` rejects it."""
    try:
        return re.compile(pattern, flags)
    # `re` raises ValueError for inline flags that contradict each other.
    except (re.error, OverflowError, RecursionError, ValueError) as error:
        raise Refused(Code.BAD_PATTERN, str(error)) from None


def _open_document(path: Path, mode: Literal["rb", "r+b"]) -> BinaryIO:
    """Open the file at `path`. Refused as `NOT_FOUND` if it isn't a regular file."""
    # Check before opening, because opening a named pipe would wait forever for
    # someone to write to it.
    if os.path.isfile(path):
        # The file can still be deleted between the check and the open.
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
    """Create the file at `path` and open it. Refused as `EXISTS` if one is there."""
    try:
        return open(path, "x+b")
    except FileExistsError:
        raise Refused(Code.EXISTS) from None
    except PermissionError:
        # Windows raises this, and not FileExistsError, when a folder is there.
        if os.path.isdir(path):
            raise Refused(Code.EXISTS) from None
        raise


def _check_link_can_move(source: Path, target: Path) -> None:
    """Raise if moving a relative link would make it lead somewhere else."""
    if not os.path.islink(source):
        return
    if os.path.realpath(target.parent / os.readlink(source)) != os.path.realpath(source):
        raise ValueError("a relative link can't move to where it would lead elsewhere")


def _move_document(
    source: Path, target: Path, claim: Callable[[Path], AbstractContextManager[BinaryIO]]
) -> None:
    """Rename the file at `source` to `target`, which must be free.

    The file is given its new name as a hard link, and then the old name is
    removed. Another caller could create a file at `target` at the last moment. A
    rename would overwrite that file, and creating a hard link fails instead.

    Without hard links, `claim` first creates an empty file at `target`. The rename
    then replaces only that empty file.
    """
    # Windows would allow renaming a file to its own name, so check for it here.
    if source == target:
        raise Refused(Code.EXISTS)
    with _refusing_renames():
        if os.name == "nt":
            os.rename(source, target)  # on Windows, a rename never overwrites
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
            # A network file system can report an error for a removal that worked.
            # If the old name is gone, the move succeeded. If it is still there,
            # undo the link, so that the document doesn't keep two names.
            if os.path.lexists(source):
                os.unlink(target)
                raise


@contextmanager
def _refusing_renames() -> Iterator[None]:
    """Turn the errors of a failed rename or link into `EXISTS` or `CROSS_DEVICE`."""
    try:
        yield
    except OSError as error:
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise Refused(Code.EXISTS) from None
        if error.errno == errno.EXDEV:
            raise Refused(Code.CROSS_DEVICE) from None
        raise


def _overwrite(file: BinaryIO, data: bytes) -> None:
    """Replace the whole content of an open file with `data`.

    This writes to the file descriptor and not through the file object. A file
    object buffers what it couldn't write and tries again when it is closed, and
    by then the lock is released.
    """
    descriptor = file.fileno()
    os.lseek(descriptor, 0, os.SEEK_SET)
    left = memoryview(data)
    while left:
        left = left[os.write(descriptor, left) :]
    os.ftruncate(descriptor, len(data))


def _discard(path: Path, file: BinaryIO) -> None:
    """Remove a new document that could not be written, while it is still locked.

    Nothing is removed if `path` no longer leads to that document. A rename over it
    can work and still report an error, and `path` may then hold the only copy of
    someone's document. Errors here are ignored, so that the caller sees the error
    that stopped the write.
    """
    ours = False
    with suppress(OSError):  # if the check fails, remove nothing
        ours = _still_named(path, file)
    # Windows can't remove an open file, so close it first when the lock is in
    # memory. A `flock` lock would be released by closing, so keep that file open.
    if in_memory():
        with suppress(OSError):
            file.close()
    if ours:
        with suppress(OSError):
            path.unlink()


def _still_named(path: Path, file: BinaryIO) -> bool:
    """Whether `path` still leads to the open file."""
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
                # Another caller has just created it. That is fine if it's a folder.
                if not folder.is_dir():
                    raise Refused(Code.EXISTS, "a document is where a folder is needed") from None
        yield
    except BaseException:
        for folder in reversed(made):
            with suppress(OSError):  # keep a folder that someone else now uses
                folder.rmdir()
        raise
