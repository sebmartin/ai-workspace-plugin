"""Listing artifacts, starring them and changing their text.

A starred artifact has a row in the starred file, which holds its read-when text.
Starring moves the row there, so the few starred artifacts aren't buried among the
rest. Starring writes the starred file first, so a call that stops partway leaves
the row in both files, and repeating the call finishes it.
"""

from dataclasses import replace
from datetime import date

from ai_workspace.threads.v3.adding import existing
from ai_workspace.threads.v3.indexes import Changed, Entry, KindIndexes, changing_kind
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import Place, Row, checked
from ai_workspace.threads.v3.thread import Thread

# A description or a read-when text longer than this is hard to scan in a list.
MAX_TEXT = 200


def _description(value: str) -> str:
    value = checked("description", value)
    if len(value) > MAX_TEXT:
        raise ThreadRefused(Code.DESCRIPTION_TOO_LONG, limit=MAX_TEXT)
    return value


def _read_when(value: str) -> str:
    value = checked("read_when", value)
    if not value:
        raise ThreadRefused(Code.WHEN_EMPTY)
    if len(value) > MAX_TEXT:
        raise ThreadRefused(Code.WHEN_TOO_LONG, limit=MAX_TEXT)
    return value


def _entry(indexes: KindIndexes, label: str) -> Entry:
    """The entry of a label that isn't retired. A starred or live row counts over a retired one."""
    entry = indexes.find(label)
    if entry.place == "retired":
        raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)
    # Refused here because `find` returns the starred row first, so a change
    # would replace that row with itself and delete the live row of another link.
    links: list[str] = []
    for place in ("starred", "live"):
        for row in indexes.rows(place):
            if row.label == label and row.link not in links:
                links.append(row.link)
    if len(links) > 1:
        raise ThreadRefused(Code.LABEL_CONFLICT, label=label, links=tuple(links))
    return entry


def list_artifact(
    thread: Thread,
    path: str,
    title: str,
    description: str = "",
    *,
    added: date | None = None,
) -> Changed:
    """Add a file, or a folder with a document in it, to the artifacts index.

    The title is the caller's. Only the live index is written.
    """
    today = date.today()
    with changing_kind(thread, "artifacts") as (docs, indexes):
        title = checked("title", title)
        description = _description(description)
        link = existing(docs, thread.root, indexes, path)
        row = Row(
            indexes.next_label(),
            title,
            link,
            description=description,
            added=(added or today).isoformat(),
        )
        indexes.put("live", row)
        indexes.write("live")
    return Changed(entries=(Entry("artifacts", "live", row),))


def star_artifact(thread: Thread, label: str, read_when: str) -> Changed:
    """Move a live artifact to the starred file, with its read-when text.

    Starring one that is already starred replaces its read-when text.
    """
    with changing_kind(thread, "artifacts") as (_, indexes):
        read_when = _read_when(read_when)
        row = replace(_entry(indexes, label).row, read_when=read_when)
        indexes.put("starred", row)
        indexes.drop(label, "live")
        indexes.write("starred", "live")
    return Changed(entries=(Entry("artifacts", "starred", row),))


def unstar_artifact(thread: Thread, label: str) -> Changed:
    """Move a starred artifact to the bottom of the live index.

    Its read-when text is dropped.
    """
    with changing_kind(thread, "artifacts") as (_, indexes):
        entry = _entry(indexes, label)
        if entry.place != "starred":
            raise ThreadRefused(Code.NOT_STARRED, label=label)
        row = replace(entry.row, read_when="")
        indexes.put("live", row)
        indexes.drop(label, "starred")
        indexes.write("live", "starred")
    return Changed(entries=(Entry("artifacts", "live", row),))


def change_artifact(
    thread: Thread,
    label: str,
    *,
    description: str | None = None,
    read_when: str | None = None,
) -> Changed:
    """Change the description of an artifact, and its read-when text if it is starred.

    Only the file the row is in is written.
    """
    with changing_kind(thread, "artifacts") as (_, indexes):
        entry = _entry(indexes, label)
        place: Place = entry.place
        if read_when is not None and place != "starred":
            raise ThreadRefused(Code.NOT_STARRED, label=label)
        row = entry.row
        if description is not None:
            row = replace(row, description=_description(description))
        if read_when is not None:
            row = replace(row, read_when=_read_when(read_when))
        indexes.put(place, row)
        indexes.write(place)
    return Changed(entries=(Entry("artifacts", place, row),))
