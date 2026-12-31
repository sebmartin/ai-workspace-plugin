"""Looking up the entries of a thread, and changing their rows.

Nothing is locked for a lookup. A change holds what `changing_kind` does, and
changes the row in the place where `find` reports the entry.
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

    False means that the file has a block that couldn't be updated.
    """
    try:
        found = docs.frontmatter(key)
        if "title" in found.fields:
            docs.set_frontmatter(key, {"title": title}, found.version)
    except Refused as refused:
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
    and the result holds the entry and says why in `title_problem`.
    """
    link = inside(path)
    kind = _kind_at(link)
    if kind is None:
        return Changed()
    with changing_kind(thread, kind) as (docs, indexes):
        entry = indexes.at(link)
        if entry is None:
            return Changed()
        found = title_in(text_of(docs, thread.key(link)))
        if found.problem:
            return Changed(entries=(entry,), title_problem=found.problem)
        if found.title is None or found.title == entry.row.title:
            return Changed()
        row = replace(entry.row, title=found.title)
        indexes.put(entry.place, row)
        _rewrite(indexes, entry.place)
    return Changed(entries=(Entry(kind, entry.place, row),))


def point_at(thread: Thread, label: str, path: str) -> Changed:
    """Point the row of an entry at another file, for one moved outside the tools.

    The label, title and place stay, and neither file is touched.
    """
    with changing_kind(thread, kind_of(label)) as (docs, indexes):
        entry = indexes.find(label)
        if inside(path) == entry.row.link:
            return Changed(entries=(entry,))
        row = replace(entry.row, link=existing(docs, thread.root, indexes, path))
        # Not `put`, which takes a row with another link to be another entry.
        indexes.set_rows(
            entry.place,
            [row if other.label == label else other for other in indexes.rows(entry.place)],
        )
        _rewrite(indexes, entry.place)
    return Changed(entries=(Entry(entry.kind, entry.place, row),))


def remove_row(thread: Thread, label: str) -> Changed:
    """Remove the row of an entry that was added by mistake. Its file is left alone.

    The label goes from every index of its kind. `entries` holds the row that
    counted, and also any other with the same label that led somewhere else.
    """
    with changing_kind(thread, kind_of(label)) as (_, indexes):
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
        # partway leaves the entry as it was found.
        _rewrite(indexes, *reversed(places))
        waiting, emptied = signals(before, indexes.rows("live"))
    return Changed(entries=tuple(removed.values()), next=waiting, next_empty=emptied)
