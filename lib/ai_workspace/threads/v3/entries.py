"""Looking up the entries of a thread, and changing their rows.

Nothing is locked to list or find entries. A change holds what `changing_kind`
does, and changes the row that counts. `remove_row` takes the label out of every index.
"""

from collections.abc import Sequence
from dataclasses import replace

from mddb import Code as StorageCode
from mddb import Documents, Refused

from ai_workspace.threads.v3.adding import existing
from ai_workspace.threads.v3.indexes import (
    Changed,
    Entry,
    KindIndexes,
    changing_kind,
    kind_of,
)
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import (
    KINDS,
    LIVE_STATES,
    RETIRED_STATES,
    Kind,
    Place,
    checked,
    files_of,
    is_url,
)
from ai_workspace.threads.v3.thread import (
    README,
    Thread,
    check_still_there,
    inside,
    text_of,
)
from ai_workspace.threads.v3.tiers import signals
from ai_workspace.threads.v3.titles import title_in


def list_entries(thread: Thread, kind: Kind, states: Sequence[str] = ()) -> list[Entry]:
    """The entries of a kind: starred, live, then retired.

    Without `states`, the retired ones are left out. With them, the entries in
    one of those states are listed, retired or not.
    """
    allowed = (*LIVE_STATES[kind], *RETIRED_STATES[kind])
    for state in states:
        if state not in allowed:
            raise ThreadRefused(Code.STATE_UNKNOWN, state=state, allowed=allowed)
    entries = KindIndexes(thread.storage, thread.root, kind).entries()
    if states:
        return [entry for entry in entries if entry.row.state in states]
    return [entry for entry in entries if entry.place != "retired"]


def find_label(thread: Thread, label: str) -> Entry:
    return KindIndexes(thread.storage, thread.root, kind_of(label)).find(label)


def _kind_at(link: str) -> Kind | None:
    """The kind whose entries can have their file at `link`, or None."""
    # An entry's file is in the folder of its kind, which has the kind's name.
    folder = link.split("/")[1]
    return next((kind for kind in KINDS if kind == folder), None)


def find_path(thread: Thread, path: str) -> Entry | None:
    """The entry whose row links to a path in the thread, or None."""
    link = inside(path)
    if kind := _kind_at(link):
        return KindIndexes(thread.storage, thread.root, kind).at(link)
    # No index is read for such a path, so the thread is looked for here.
    check_still_there(thread.storage, [thread.key(README)])
    return None


def _rewrite(indexes: KindIndexes, *places: Place) -> None:
    """Write these index files, and then the README if it has changed."""
    indexes.write(*places)
    indexes.write_readme()


def _set_title(docs: Documents, key: str, title: str) -> bool:
    """Set the `title` field of a file that has one.

    False means that the file has a block that couldn't be updated. A file that
    another caller is changing is not such a file, so that refusal is passed on.
    """
    try:
        found = docs.frontmatter(key)
        if "title" in found.fields:
            docs.set_frontmatter(key, {"title": title}, found.version)
    except Refused as refused:
        if refused.code in (StorageCode.STALE, StorageCode.BUSY):
            raise
        # A folder, a missing file and a file that isn't text have no block.
        return refused.code in (StorageCode.NOT_FOUND, StorageCode.BINARY)
    return True


def rename(thread: Thread, label: str, title: str) -> Changed:
    """Give an entry a new title, in its row and in its file if that has a `title`.

    A block is never added to a file. One that can't be updated is named in
    `file_unchanged`, and the row changes all the same.
    """
    with changing_kind(thread, kind_of(label)) as (docs, indexes):
        title = checked("title", title)
        entry = indexes.find(label)
        row = replace(entry.row, title=title)
        indexes.put(entry.place, row)
        unchanged = ()
        if not is_url(row.link) and not _set_title(docs, thread.key(row.link), title):
            unchanged = (row.link,)
        _rewrite(indexes, entry.place)
    return Changed(
        entries=(Entry(entry.kind, entry.place, row),), file_unchanged=unchanged
    )


def copy_title(thread: Thread, path: str) -> Changed:
    """Copy the title of a file to its row. To be called after any write of a file.

    The result is empty if there is nothing to copy: no row, no title in the
    file, or the same one. A title that can't be used leaves the row as it is,
    and the result holds the entry and says why in `title_problem`. So does a
    damaged index or README, without the entry if it couldn't be looked up: the
    file is already written, so the call that wrote it must not be refused.
    """
    link = inside(path)
    kind = _kind_at(link)
    if kind is None:
        return Changed()
    key = thread.key(link)
    found = title_in(text_of(thread.storage, key))
    if found.title is None and not found.problem:
        return Changed()
    entry = None
    [live] = [file.name for file in files_of(kind) if file.place == "live"]
    try:
        # Looked up first without the README, since `changing_kind` refuses a
        # damaged one even if there turns out to be nothing to write. The live
        # index is held, so that no row moves between the reads of the files.
        with thread.changing(live) as docs:
            entry = KindIndexes(docs, thread.root, kind).at(link)
        if entry is None:
            return Changed()
        if found.problem:
            return Changed(entries=(entry,), title_problem=found.problem)
        # A todo with the same title goes on, because an earlier call may have
        # written its row and stopped before the README.
        if found.title == entry.row.title and kind != "todos":
            return Changed()
        with changing_kind(thread, kind) as (docs, indexes):
            entry = indexes.at(link)
            if entry is None:
                return Changed()
            found = title_in(text_of(docs, key))
            if found.problem:
                return Changed(entries=(entry,), title_problem=found.problem)
            if found.title is None:
                return Changed()
            if found.title == entry.row.title:
                indexes.write_readme()
                return Changed()
            row = replace(entry.row, title=found.title)
            indexes.put(entry.place, row)
            _rewrite(indexes, entry.place)
    except ThreadRefused as refused:
        if entry and found.title == entry.row.title:
            return Changed()
        entries = (entry,) if entry else ()
        return Changed(entries=entries, title_problem=str(refused.code))
    return Changed(entries=(Entry(kind, entry.place, row),))


def point_at(thread: Thread, label: str, path: str) -> Changed:
    """Point the row of an entry at another file, for one moved outside the tools.

    The label, title and place stay, and neither file is touched. Copies of the
    row that an unfinished change left in other indexes are pointed there too.
    """
    with changing_kind(thread, kind_of(label)) as (docs, indexes):
        entry = indexes.find(label)
        old = entry.row.link
        if inside(path) == old:
            # An earlier call may have stopped before the README.
            indexes.write_readme()
            return Changed(entries=(entry,))
        # Its copies may be at the new path, if an earlier call stopped partway.
        link = existing(docs, thread.root, indexes, path, copy_of=entry.row)
        places: list[Place] = []
        for file in files_of(indexes.kind):
            rows = indexes.rows(file.place)
            # Not `put`, which takes a row with another link to be another entry.
            pointed = [
                replace(row, link=link) if (row.label, row.link) == (label, old) else row
                for row in rows
            ]
            if pointed != rows:
                indexes.set_rows(file.place, pointed)
                places.append(file.place)
        # The file that counts is written last, so that a call which stops
        # partway is not taken for done, and repeating it finishes it.
        _rewrite(indexes, *reversed(places))
    row = replace(entry.row, link=link)
    return Changed(entries=(Entry(entry.kind, entry.place, row),))


def remove_row(thread: Thread, label: str) -> Changed:
    """Remove the row of an entry that was added by mistake. Its file is left alone.

    The label goes from every index of its kind. `entries` holds the row that
    counted, and also any other with the same label that led somewhere else. It
    is empty for a repeated call that only had the README left to rewrite.
    """
    with changing_kind(thread, kind_of(label)) as (_, indexes):
        held = any(entry.row.label == label for entry in indexes.entries())
        if not held and indexes.readme_drops(label):
            # An earlier call took the row out and stopped before the README.
            indexes.write_readme()
            return Changed()
        indexes.find(label)  # refuses a label that no file holds
        before = indexes.rows("live")
        removed: dict[str, Entry] = {}
        places: list[Place] = []
        for file in files_of(indexes.kind):
            for row in indexes.rows(file.place):
                if row.label == label:
                    removed.setdefault(row.link, Entry(indexes.kind, file.place, row))
                    places.append(file.place)
        indexes.drop(label, *places)
        # The file that counts is written last, so that a call which stops
        # between indexes leaves the entry as it was found. One that stops at the
        # README is finished by repeating it.
        _rewrite(indexes, *reversed(places))
        waiting, emptied = signals(before, indexes.rows("live"))
    return Changed(entries=tuple(removed.values()), next=waiting, next_empty=emptied)
