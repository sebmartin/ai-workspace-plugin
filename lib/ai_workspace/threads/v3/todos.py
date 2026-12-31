"""Adding todos, and moving them between and within the tiers."""

from collections.abc import Sequence
from datetime import date

from ai_workspace.threads.v3.adding import prepare
from ai_workspace.threads.v3.indexes import Changed, Entry, KindIndexes, changing_kind
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import Row
from ai_workspace.threads.v3.thread import Thread
from ai_workspace.threads.v3.tiers import TIERS, landing, moved, reordered, signals, spot


def _check_state(state: str) -> None:
    if state not in TIERS:
        raise ThreadRefused(Code.STATE_UNKNOWN, state=state, allowed=TIERS)


def add_todo(
    thread: Thread,
    title: str = "",
    *,
    link: str = "",
    text: str | None = None,
    state: str = "backlog",
    place: str = "",
    added: date | None = None,
) -> Changed:
    """Add a todo to the tier `state` names.

    `link` is a file in `todos/` or a URL. `text` is that of a new file, written
    at `link`, or under a name made from the title when there is no `link`.
    """
    today = date.today()
    with changing_kind(thread, "todos") as (docs, indexes):
        _check_state(state)
        before = indexes.rows("live")
        at = spot(before, place, state) if place.strip() else landing(before, state)
        new = prepare(
            docs, thread.root, indexes,
            title=title, path=link, text=text, today=today,
        )
        row = Row(
            indexes.next_label(),
            new.title,
            new.link,
            state=state,
            added=(added or today).isoformat(),
        )
        indexes.put("live", row, at)
        if new.text is not None:
            # As bytes, so that line endings and a byte order mark stay as given.
            docs.write(thread.key(new.link), new.text.encode())
        indexes.write("live")
        indexes.write_readme()
        waiting, emptied = signals(before, indexes.rows("live"))
    return Changed(
        entries=(Entry("todos", "live", row),),
        title_problem=new.title_problem,
        next=waiting,
        next_empty=emptied,
    )


def _rewritten(
    indexes: KindIndexes, rows: list[Row], labels: Sequence[str]
) -> Changed:
    """Write the live todos as `rows`, and report on the todos `labels` name."""
    before = indexes.rows("live")
    indexes.set_rows("live", rows)
    indexes.write("live")
    indexes.write_readme()
    waiting, emptied = signals(before, rows)
    return Changed(
        entries=tuple(indexes.find(label) for label in labels),
        next=waiting,
        next_empty=emptied,
    )


def set_todo_state(thread: Thread, label: str, state: str) -> Changed:
    """Move a live todo to another tier. Its file is left as it is."""
    with changing_kind(thread, "todos") as (_, indexes):
        _check_state(state)
        rows = indexes.rows("live")
        # A retired todo is brought back before it can have a tier.
        if all(row.label != label for row in rows):
            raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)
        return _rewritten(indexes, moved(rows, label, state), [label])


def order_todos(thread: Thread, labels: Sequence[str], place: str = "") -> Changed:
    """Move the named todos together, in the order given. See `tiers.reordered`."""
    with changing_kind(thread, "todos") as (_, indexes):
        if not labels:
            raise ThreadRefused(Code.IDS_REQUIRED)
        if repeated := [label for label in dict.fromkeys(labels) if labels.count(label) > 1]:
            raise ThreadRefused(Code.DUPLICATE_ID, labels=repeated)
        return _rewritten(indexes, reordered(indexes.rows("live"), labels, place), labels)
