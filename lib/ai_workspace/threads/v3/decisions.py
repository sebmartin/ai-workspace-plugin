"""Logging decisions, replacing them and changing them."""

import posixpath
from collections.abc import Sequence
from dataclasses import replace
from datetime import date

from mddb import Documents, Refused

from ai_workspace.threads.v3.adding import prepare
from ai_workspace.threads.v3.indexes import Changed, Entry, KindIndexes, changing_kind
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import LIVE_STATES, Row, checked, encode_link
from ai_workspace.threads.v3.thread import Thread

_FIELD = "superseded_by"


def _check_state(state: str) -> None:
    allowed = LIVE_STATES["decisions"]
    if state not in allowed:
        raise ThreadRefused(Code.STATE_UNKNOWN, state=state, allowed=allowed)


def _live(indexes: KindIndexes, label: str) -> Row:
    """The row of a decision that isn't retired."""
    for row in indexes.rows("live"):
        if row.label == label:
            return row
    raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)


def set_superseded_by(docs: Documents, root: str, link: str, value: str | None) -> bool:
    """Set `superseded_by` in the file of a decision, or remove it if `value` is None.

    False means that the file couldn't be updated and was left alone.
    """
    key = f"{root}/{link.removeprefix('./')}"
    try:
        found = docs.frontmatter(key)
        if value is not None or _FIELD in found.fields:
            docs.set_frontmatter(key, {_FIELD: value}, found.version)
    except Refused:
        return False
    return True


def _link_from(old: str, new: Row) -> str:
    """A Markdown link to the decision `new`, to be written in the file at `old`."""
    path = posixpath.relpath(new.link, posixpath.dirname(old))
    if not path.startswith("../"):
        path = f"./{path}"
    return f"[{new.label}]({encode_link(path)})"


def log_decision(
    thread: Thread,
    title: str = "",
    summary: str = "",
    *,
    path: str = "",
    text: str | None = None,
    state: str = "proposed",
    replaces: Sequence[str] = (),
    added: date | None = None,
) -> Changed:
    """Add a decision, and retire those that `replaces` names as superseded.

    `path` is a file in `decisions/`. `text` is that of a new file, written at
    `path`, or under a name made from the title when there is no `path`. Each
    replaced file is told what replaced it. The entries of the result are the new
    decision and then the replaced ones.
    """
    today = date.today()
    with changing_kind(thread, "decisions") as (docs, indexes):
        _check_state(state)
        summary = checked("summary", summary)
        replaced = [_live(indexes, label) for label in dict.fromkeys(replaces)]
        new = prepare(
            docs, thread.root, indexes,
            title=title, path=path, text=text, today=today,
        )
        row = Row(
            indexes.next_label(),
            new.title,
            new.link,
            state=state,
            summary=summary,
            added=(added or today).isoformat(),
        )
        retired = [replace(old, state="superseded") for old in replaced]
        indexes.put("live", row)
        # Done here because it can refuse with `LABEL_CONFLICT`.
        for old in retired:
            indexes.put("retired", old)
        if new.text is not None:
            # As bytes, so that line endings and a byte order mark stay as given.
            docs.write(thread.key(new.link), new.text.encode())
        unchanged = tuple(
            old.link
            for old in retired
            if not set_superseded_by(docs, thread.root, old.link, _link_from(old.link, row))
        )
        # A replaced row leaves the live index only once it is in the retired one.
        indexes.write("live", "retired")
        for old in retired:
            indexes.drop(old.label, "live")
        indexes.write("live")
    return Changed(
        entries=(
            Entry("decisions", "live", row),
            *(Entry("decisions", "retired", old) for old in retired),
        ),
        file_unchanged=unchanged,
        title_problem=new.title_problem,
    )


def change_decision(
    thread: Thread, label: str, *, state: str | None = None, summary: str | None = None
) -> Changed:
    """Change the state or summary of a live decision. Its file is left as it is."""
    with changing_kind(thread, "decisions") as (_, indexes):
        if state is not None:
            _check_state(state)
        row = _live(indexes, label)
        if state is not None:
            row = replace(row, state=state)
        if summary is not None:
            row = replace(row, summary=checked("summary", summary))
        indexes.put("live", row)
        indexes.write("live")
    return Changed(entries=(Entry("decisions", "live", row),))
