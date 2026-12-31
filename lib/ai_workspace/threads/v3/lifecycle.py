"""Retiring entries and bringing them back.

An entry keeps its label in both directions. The row is added to the file it
moves to before it leaves the one it was in, so a call that stops partway leaves
it in both, and repeating the call finishes it.
"""

from dataclasses import replace

from ai_workspace.threads.v3.decisions import set_superseded_by
from ai_workspace.threads.v3.indexes import (
    Changed,
    Entry,
    KindIndexes,
    changing_kind,
    kind_of,
)
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import (
    LIVE_STATES,
    RETIRED_STATES,
    Kind,
    Place,
    Row,
    files_of,
)
from ai_workspace.threads.v3.thread import Thread
from ai_workspace.threads.v3.tiers import landing, moved, signals


def _kind(label: str) -> Kind:
    """The kind of an entry that can be retired."""
    kind = kind_of(label)
    if not RETIRED_STATES[kind]:
        raise ThreadRefused(Code.NOT_RETIRABLE, label=label)
    return kind


def _rows_of(indexes: KindIndexes, label: str) -> dict[Place, Row]:
    """The row of a label in each file that has one, the one that counts first.

    Rows that lead to different places are two entries, and moving one would lose
    the other.
    """
    found: dict[Place, Row] = {
        file.place: row
        for file in files_of(indexes.kind)
        for row in indexes.rows(file.place)
        if row.label == label
    }
    if not found:
        raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)
    links = tuple(dict.fromkeys(row.link for row in found.values()))
    if len(links) > 1:
        raise ThreadRefused(Code.LABEL_CONFLICT, label=label, links=links)
    return found


def retire(thread: Thread, label: str, state: str) -> Changed:
    """Move an entry to the retired file of its kind, with `state` saying why.

    Retiring again with the same state succeeds. A starred artifact loses its
    read-when text, which the result holds in `star_dropped`.
    """
    kind = _kind(label)
    with changing_kind(thread, kind) as (_, indexes):
        allowed = RETIRED_STATES[kind]
        if state not in allowed:
            raise ThreadRefused(Code.STATE_UNKNOWN, state=state, allowed=allowed)
        found = _rows_of(indexes, label)
        holding: list[Place] = [place for place in found if place != "retired"]
        before = indexes.rows("live")
        if holding:
            row = replace(found[holding[0]], state=state, read_when="")
            indexes.put("retired", row)
            indexes.drop(label, *holding)
            indexes.write("retired", *holding)
        else:
            row = found["retired"]
            if row.state != state:
                raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label, state=row.state)
        # Also for a repeated call, which may have stopped before the README.
        indexes.write_readme()
        waiting, emptied = signals(before, indexes.rows("live"))
    starred = found.get("starred")
    return Changed(
        entries=(Entry(kind, "retired", row),),
        next=waiting,
        next_empty=emptied,
        star_dropped=starred.read_when if starred else "",
    )


def bring_back(thread: Thread, label: str, state: str = "") -> Changed:
    """Move a retired entry back to the live file of its kind, in `state`.

    Artifacts have no live state, so none is given for one. A todo lands where a
    new one with that state would.
    """
    kind = _kind(label)
    with changing_kind(thread, kind) as (docs, indexes):
        allowed = LIVE_STATES[kind]
        if state not in (allowed or ("",)):
            raise ThreadRefused(Code.STATE_UNKNOWN, state=state, allowed=allowed)
        found = _rows_of(indexes, label)
        before = indexes.rows("live")
        if "retired" not in found:
            # A todo that is where it was asked to be may have a README behind it.
            if kind != "todos" or found["live"].state != state:
                raise ThreadRefused(Code.NOT_RETIRED, label=label)
            indexes.write_readme()
            return Changed(entries=(Entry(kind, "live", found["live"]),))

        # A row beside the retired one is from a call that stopped partway. A
        # starred artifact stays starred, so that it has one row.
        place: Place = "starred" if "starred" in found else "live"
        row = found.get(place) or found["retired"]
        row = replace(row, state=state)
        if kind == "todos" and place in found:
            indexes.set_rows("live", moved(before, label, state))
        elif kind == "todos":
            indexes.put("live", row, landing(before, state))
        else:
            indexes.put(place, row)
        indexes.drop(label, "retired")
        unchanged = ()
        if kind == "decisions" and not set_superseded_by(docs, thread.root, row.link, None):
            unchanged = (row.link,)
        indexes.write(place, "retired")
        indexes.write_readme()
        waiting, emptied = signals(before, indexes.rows("live"))
    return Changed(
        entries=(Entry(kind, place, row),),
        file_unchanged=unchanged,
        next=waiting,
        next_empty=emptied,
    )
