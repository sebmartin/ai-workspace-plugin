"""Moving a file or folder together with the rows that link to it.

A folder can hold the files of any row, so a move holds the live index of every
kind, and the README. The file or folder is moved first, so a move that stops
partway leaves rows that `point_at` can put right.
"""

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
# The thread's own files and folders.
_FIXED = frozenset(
    f"./{name}" for name in (README, MEMORY, MARKER, *FOLDERS, *(file.name for file in INDEX_FILES))
)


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


def _moved(row: Row, source: str, target: str) -> Row:
    """The row as it is once `source` is at `target`."""
    if row.link != source and not row.link.startswith(f"{source}/"):
        return row
    return replace(row, link=target + row.link.removeprefix(source))


def _check_link(kinds: list[KindIndexes], indexes: KindIndexes, link: str, to: str) -> None:
    """Refuse a link that a row of this kind can't be given.

    It must be asked before any row in memory is changed, so that `at` finds only
    the rows that are not being moved.
    """
    # The folder of each kind has the kind's name.
    if not link.startswith(f"./{indexes.kind}/"):
        raise ThreadRefused(Code.WRONG_FOLDER, path=to, folder=indexes.kind)
    checked("link", link)
    for other in kinds:
        if entry := other.at(link):
            raise ThreadRefused(
                Code.ALREADY_INDEXED,
                label=entry.row.label,
                title=entry.row.title,
                path=link,
            )


def move(thread: Thread, path: str, to: str) -> Changed:
    """Move a file or folder, and change every row whose link leads into it.

    `entries` holds those rows. Links in the text of files are left as they are.
    """
    with thread.changing(*_LIVE_INDEXES, README) as docs:
        source, target = inside(path), inside(to)
        if source in _FIXED:
            raise ThreadRefused(Code.NOT_MOVABLE, path=source)
        key, new_key = thread.key(source), thread.key(target)
        version = _version_of(docs, key, source)
        if target.startswith(f"{source}/"):
            raise ThreadRefused(Code.INTO_ITSELF, path=source, to=target)
        if exists(docs, new_key):
            raise ThreadRefused(Code.EXISTS, path=target)

        kinds = [KindIndexes(docs, thread.root, kind) for kind in KINDS]
        entries: list[Entry] = []
        changes: list[tuple[KindIndexes, Place, list[Row]]] = []
        for indexes in kinds:
            for file in files_of(indexes.kind):
                before = indexes.rows(file.place)
                after = [_moved(row, source, target) for row in before]
                if after == before:
                    continue
                for old, new in zip(before, after, strict=True):
                    if new != old:
                        _check_link(kinds, indexes, new.link, target)
                        entries.append(Entry(indexes.kind, file.place, new))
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
