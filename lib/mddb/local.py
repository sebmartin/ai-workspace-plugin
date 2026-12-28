"""Documents as files on this machine.

A change to an existing document opens it without truncating, locks it, checks
that its name still points to the locked file and that it has the version the
change is based on, and writes in place. A file is never replaced by another:
a lock belongs to the file and not to its name, so callers waiting for the old
file would be let in beside those locking the new one. The cost is that a crash
during a write can leave a file cut short.
"""

import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext, suppress
from pathlib import Path
from typing import BinaryIO, Literal

from mddb.interface import Code, Document, Documents, Refused, Storage, Written
from mddb.keys import Workspaces
from mddb.locks import Identity, identity, locked
from mddb.text import Style, decode, encode, lines_of, version_of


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

    def write(self, key: str, content: str | bytes, version: str | None = None) -> Written:
        if version is None:
            return self._create(key, content)

        def new(data: bytes) -> bytes:
            if isinstance(content, bytes):
                return content
            decoded = decode(data)
            return encode(content, Style() if decoded is None else decoded[1])

        return self._change(key, version, new)

    def _create(self, key: str, content: str | bytes) -> Written:
        path = self._path(key)
        data = content if isinstance(content, bytes) else encode(content, Style())
        with (
            _folders_for(path),
            _new_document(path) as file,
            self._locked(file, exclusive=True),
        ):
            # Another caller can reach the empty file before it is locked. A read
            # then finds it empty. A caller that keeps the lock until this one
            # is BUSY leaves the file behind: removing it without the lock could
            # lose what that caller writes to it.
            if os.fstat(file.fileno()).st_size or not _still_named(path, file):
                raise Refused(Code.EXISTS)
            _overwrite(file, data)
        return Written(version=version_of(data))

    def _path(self, key: str) -> Path:
        return self._places.path(key)

    def _locked(self, file: BinaryIO, *, exclusive: bool) -> AbstractContextManager[bool]:
        """Lock a file, unless this caller holds it already."""
        if identity(file) in self._held:
            return nullcontext(False)
        return locked(file, exclusive=exclusive, timeout=self._timeout)

    def _contents(self, path: Path) -> bytes:
        """The bytes of a document, read while no one is writing it."""
        with _open_document(path, "rb") as file, self._locked(file, exclusive=False):
            return file.read()

    @contextmanager
    def _current(self, key: str, version: str) -> Iterator[tuple[BinaryIO, bytes, bool]]:
        """The document at `version`, locked for a change.

        Yields the open file, its bytes, and what `_locked` yielded.
        """
        path = self._path(key)
        try:
            file = _open_document(path, "r+b")
        except Refused:
            raise Refused(Code.STALE) from None
        with file, self._locked(file, exclusive=True) as on_file:
            data = file.read()
            # The file may have been moved or deleted while we waited for it.
            if not _still_named(path, file) or version_of(data) != version:
                raise Refused(Code.STALE)
            yield file, data, on_file

    def _change(self, key: str, version: str, new: Callable[[bytes], bytes]) -> Written:
        with self._current(key, version) as (file, data, _):
            changed = new(data)
            _overwrite(file, changed)
        return Written(version=version_of(changed))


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


def _open_document(path: Path, mode: Literal["rb", "r+b"]) -> BinaryIO:
    """Open the file at `path`, or `NOT_FOUND` if no regular file is there."""
    # Checked first: opening a FIFO would wait for someone to write to it.
    if os.path.isfile(path):
        # It can go between the check and the open.
        with suppress(FileNotFoundError):
            return open(path, mode)
    raise Refused(Code.NOT_FOUND)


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


def _overwrite(file: BinaryIO, data: bytes) -> None:
    """Make `data` the whole of an open file."""
    file.seek(0)
    file.write(data)
    file.truncate()
    file.flush()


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
