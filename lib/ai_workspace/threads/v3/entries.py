"""Looking up the entries of a thread. Nothing is locked."""

from collections.abc import Sequence

from ai_workspace.threads.v3.indexes import Entry, KindIndexes, kind_of
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import KINDS, LIVE_STATES, RETIRED_STATES, Kind
from ai_workspace.threads.v3.thread import (
    README,
    Thread,
    check_still_there,
    inside,
)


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


def find_path(thread: Thread, path: str) -> Entry | None:
    """The entry whose row links to a path in the thread, or None."""
    link = inside(path)
    # An entry's file is in the folder of its kind, which has the kind's name.
    folder = link.split("/")[1]
    for kind in KINDS:
        if kind == folder:
            return KindIndexes(thread.storage, thread.root, kind).at(link)
    # No index is read for such a path, so the thread is looked for here.
    check_still_there(thread.storage, [thread.key(README)])
    return None
