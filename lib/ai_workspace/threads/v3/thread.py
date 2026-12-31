"""A thread in storage: its names, its paths, and holding its documents."""

from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass

from mddb import Code as StorageCode
from mddb import Document, Documents, Refused, Storage

from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import INDEX_FILES

README = "README.md"
MEMORY = "memory.md"
MARKER = "schema-version"
FOLDERS = ("todos", "decisions", "artifacts", "sessions", "attachments")


@dataclass(frozen=True)
class Thread:
    """One thread. `root` is the key prefix of its folder."""

    storage: Storage
    root: str

    def key(self, path: str) -> str:
        """The storage key of a path in the thread, written with or without `./`."""
        return f"{self.root}/{path.removeprefix('./')}"

    def changing(self, *names: str) -> AbstractContextManager[Documents]:
        """Hold these documents of the thread. See `holding`."""
        return holding(self.storage, [self.key(name) for name in names])


@contextmanager
def holding(storage: Storage, keys: Sequence[str]) -> Iterator[Documents]:
    """`storage.hold`, saying what is wrong with a thread that can't be held.

    A refusal raised inside the block is passed on as it is.
    """
    with ExitStack() as stack:
        try:
            docs = stack.enter_context(storage.hold(*keys))
        except Refused as refused:
            if refused.code in (StorageCode.NOT_FOUND, StorageCode.STALE):
                _check_still_there(storage, keys)
            raise
        yield docs


def _check_still_there(docs: Documents, keys: Sequence[str]) -> None:
    """Refuse for the first key whose thread or index file is gone."""
    indexes = {file.name for file in INDEX_FILES}
    for key in keys:
        folder, name = key.rsplit("/", 1)
        if not exists(docs, f"{folder}/{README}"):
            raise _no_such_thread(folder)
        if name in indexes and not exists(docs, key):
            raise ThreadRefused(Code.INDEX_UNREADABLE, file=name, lines=[])


def _no_such_thread(root: str) -> ThreadRefused:
    return ThreadRefused(Code.NO_SUCH_THREAD, thread=root.rsplit("/", 1)[-1])


def inside(path: str) -> str:
    """A path in a thread, written as `./a/b.md`.

    A path that is absolute, leads out of the thread or names the thread itself is
    refused with `OUTSIDE_THREAD`.
    """
    parts: list[str] = []
    for part in path.split("/"):
        if part == "..":
            if not parts:
                break
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    else:
        if parts and not path.startswith("/"):
            return "./" + "/".join(parts)
    raise ThreadRefused(Code.OUTSIDE_THREAD, path=path)


def exists(docs: Documents, key: str) -> bool:
    """Whether a document is at the key or somewhere below it."""
    try:
        return bool(docs.glob("**", key))
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return False


def text_of(docs: Documents, key: str) -> str | None:
    """The text of a document, or None if there is none or it is binary."""
    try:
        return docs.read(key).content
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return None


def readme_of(docs: Documents, root: str) -> Document:
    """The README of the thread at `root`. Its content is text.

    A thread without one is `NO_SUCH_THREAD`.
    """
    try:
        readme = docs.read(f"{root}/{README}")
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        raise _no_such_thread(root) from None
    if readme.content is None:
        raise ThreadRefused(Code.README_UNREADABLE, reason=f"{README} is not text")
    return readme
