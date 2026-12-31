"""Moving a file or folder together with the rows that link to it.

A folder can hold the files of any row, so a move holds the live index of every
kind, and the README. The file or folder is moved first, so a move that stops
partway leaves rows that `point_at` can put right.
"""

import unicodedata
from dataclasses import replace

from mddb import Code as StorageCode
from mddb import Documents, Refused

from ai_workspace.threads.v3.indexes import Changed, Entry, KindIndexes
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import (
    INDEX_FILES,
    KINDS,
    Place,
    Row,
    checked,
    files_of,
    is_url,
)
from ai_workspace.threads.v3.thread import (
    FOLDERS,
    MARKER,
    MEMORY,
    README,
    Thread,
    exists,
    inside,
)
from ai_workspace.threads.v3.tiers import NEXT, STARTED

_LIVE_INDEXES = tuple(file.name for file in INDEX_FILES if file.place == "live")


def _folded(path: str) -> str:
    """`path` as a disk that ignores case and Unicode form compares it."""
    return unicodedata.normalize("NFC", path).casefold()


# The thread's own files and folders, and the folders alone.
_FIXED = frozenset(
    _folded(f"./{name}")
    for name in (README, MEMORY, MARKER, *FOLDERS, *(file.name for file in INDEX_FILES))
)
_FOLDER_NAMES = frozenset(_folded(f"./{name}") for name in FOLDERS)


def _version_of(docs: Documents, key: str, link: str) -> str | None:
    """The version of the document at the key, or None for a folder."""
    try:
        return docs.read(key).version
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        if not exists(docs, key):
            raise ThreadRefused(Code.MISSING, path=link) from None
        return None


def _split_at(link: str, path: str) -> tuple[str, str] | None:
    """A row's link as the part that may spell `path`, and what comes after it.

    A link typed by hand, such as `./a//b.md`, is read as storage reads it.
    """
    if is_url(link):
        return None
    try:
        parts = inside(link).split("/")
    except ThreadRefused:
        return None
    depth = len(path.split("/"))
    head = "/".join(parts[:depth])
    if _folded(head) != _folded(path):
        return None
    return head, "".join(f"/{part}" for part in parts[depth:])


def _seen_at(docs: Documents, thread: Thread, path: str) -> list[tuple[str, float | None, str]]:
    """The name, time and version of each document at or under `path`.

    Unlike a walk from above, this sees a path that starts with a dot, is under
    `node_modules` or goes through a symlink.
    """
    key = thread.key(path)
    if not exists(docs, key):
        return []
    return [
        (found.key.removeprefix(key), found.modified, docs.read(found.key).version)
        for found in docs.glob("**", key)
    ]


def _rest_after(docs: Documents, thread: Thread, link: str, source: str) -> str | None:
    """What follows `source` in a row's link, or None if the row doesn't lead into it."""
    split = _split_at(link, source)
    if split is None:
        return None
    head, rest = split
    if head == source:
        return rest
    # Another spelling. A disk that takes both for one file finds the same there.
    same = _seen_at(docs, thread, head) == _seen_at(docs, thread, source)
    return rest if same else None


def _leads_to(docs: Documents, thread: Thread, link: str, target: str) -> bool:
    """Whether a row would lead to what is moved to `target`, where nothing is yet."""
    split = _split_at(link, target)
    if split is None:
        return False
    head = split[0]
    # Another spelling with no file may name the target, on a disk that ignores case.
    return head == target or not exists(docs, thread.key(head))


def move(thread: Thread, path: str, to: str) -> Changed:
    """Move a file or folder, and change every row whose link leads into it.

    `entries` holds those rows. Links in the text of files are left as they are.
    """
    with thread.changing(*_LIVE_INDEXES, README) as docs:
        source, target = inside(path), inside(to)
        if _folded(source) in _FIXED:
            raise ThreadRefused(Code.NOT_MOVABLE, path=source)
        key, new_key = thread.key(source), thread.key(target)
        version = _version_of(docs, key, source)
        if target.startswith(f"{source}/"):
            raise ThreadRefused(Code.INTO_ITSELF, path=source, to=target)
        if exists(docs, new_key):
            raise ThreadRefused(Code.EXISTS, path=target)
        # A thread may not have a folder yet, and a file would take its name.
        if _folded(target) in _FOLDER_NAMES:
            raise ThreadRefused(Code.NOT_MOVABLE, path=target)

        kinds = [KindIndexes(docs, thread.root, kind) for kind in KINDS]
        entries: list[Entry] = []
        changes: list[tuple[KindIndexes, Place, list[Row]]] = []
        for indexes in kinds:
            # The folder of each kind has the kind's name.
            folder = f"./{indexes.kind}/"
            for file in files_of(indexes.kind):
                after: list[Row] = []
                changed = False
                for row in indexes.rows(file.place):
                    rest = _rest_after(docs, thread, row.link, source)
                    if rest is None:
                        if _leads_to(docs, thread, row.link, target):
                            raise ThreadRefused(
                                Code.ALREADY_INDEXED,
                                label=row.label,
                                title=row.title,
                                path=row.link,
                            )
                    else:
                        link = target + rest
                        if not link.startswith(folder):
                            raise ThreadRefused(
                                Code.WRONG_FOLDER, path=target, folder=indexes.kind
                            )
                        # Only for the refusal. A name may end in a space.
                        checked("link", link)
                        row = replace(row, link=link)
                        entries.append(Entry(indexes.kind, file.place, row))
                        changed = True
                    after.append(row)
                if changed:
                    changes.append((indexes, file.place, after))

        # Only the started and next todos are listed in the README.
        todos = kinds[KINDS.index("todos")]
        listed = any(
            entry.kind == "todos" and entry.row.state in (STARTED, NEXT) for entry in entries
        )
        if listed:
            todos.check_readme()

        if version is None:
            docs.move_prefix(key, new_key)
        else:
            docs.move(key, new_key, version)
        # The file of a kind that counts is written last, as `point_at` does, so
        # that repeating that can finish a move that stopped between two indexes.
        for indexes, place, after in reversed(changes):
            indexes.set_rows(place, after)
            indexes.write(place)
        if listed:
            todos.write_readme()
    return Changed(entries=tuple(entries))
