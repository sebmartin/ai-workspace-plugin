"""The text that resumes a thread.

Entry files aren't opened, apart from the session files that are shown. Sessions
are listed from their folder, so `sessions-index` is never read. Nothing is
locked or written.
"""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date

from mddb import Code as StorageCode
from mddb import Refused, frontmatter

from ai_workspace.threads.v3.indexes import KindIndexes
from ai_workspace.threads.v3.readme import section, unfenced
from ai_workspace.threads.v3.sessions import DATE_IN_NAME, date_in
from ai_workspace.threads.v3.table import Kind, Row, encode_link
from ai_workspace.threads.v3.thread import MEMORY, Thread, exists, readme_of, text_of
from ai_workspace.threads.v3.tiers import (
    BACKLOG,
    COMFORTABLE,
    NEXT,
    PARKED,
    STARTED,
    counts,
    shown,
)
from ai_workspace.threads.v3.titles import split_block

# What is spent on session bodies, in tokens. The newest session is shown whole
# however long it is. No budget here is ever quoted to the model, which would
# read it as room to fill.
SESSION_BODY_BUDGET = 4_000
# Sessions older than the full ones that still get their `summary` line.
SESSION_SUMMARIES = 5
# With more attachments than this, they are counted and not named.
ATTACHMENT_WINDOW = 12
# Past this many tokens the payload says what `memory.md` costs.
MEMORY_BUDGET = 4_000
# Past this many characters the payload says what resuming the thread costs.
SIZE_NOTICE = 54_000
# Only used for rounded estimates, so it doesn't need to fit any one tokenizer.
CHARS_PER_TOKEN = 3.5

_NO_SUMMARY = "(frontmatter is not valid YAML, so no summary; worth fixing)"
_NOT_TEXT = "(not text, so it isn't shown; worth fixing)"
# The time in a session file name, right after its date.
_TIME_IN_NAME = re.compile(r"-([01]\d|2[0-3])([0-5]\d)(?!\d)")
_HEADING = re.compile(r"#{1,6}\s")


@dataclass(frozen=True)
class _Session:
    """What the payload shows of a session file."""

    line: str
    body: str
    summary: str


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _linked(title: str, link: str) -> str:
    return f"[{title}]({encode_link(link)})"


def _rows(thread: Thread, kind: Kind) -> dict[str, list[Row]]:
    """The rows of a kind by the place that counts for each."""
    rows: dict[str, list[Row]] = {"starred": [], "live": [], "retired": []}
    for entry in KindIndexes(thread.storage, thread.root, kind).entries():
        rows[entry.place].append(entry.row)
    return rows


def _two_figures(n: int) -> int:
    """`n` rounded to two figures, so that an estimate doesn't read as measured."""
    if n < 100:
        return n
    scale = 10 ** (len(str(n)) - 2)
    return round(n / scale) * scale


def _memory(thread: Thread) -> list[str]:
    """`memory.md` whole. It comes first, since it changes how the rest is read."""
    try:
        document = thread.storage.read(thread.key(MEMORY))
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return []
    if document.content is None:
        # Said, because rules that are left out silently get broken.
        return [f"## Thread memory\n\n{MEMORY} is not text, so it isn't shown.\n"]
    memory = document.content.strip()
    if not memory:
        return []
    notice = ""
    if len(memory) > MEMORY_BUDGET * CHARS_PER_TOKEN:
        tokens = _two_figures(int(len(memory) / CHARS_PER_TOKEN))
        notice = (
            f"\nmemory.md is about ~{tokens:,} tokens and loads on every resume. "
            "At your next save, drop entries that no longer pass the test, move "
            "entries a session needs only in some situations to starred artifacts, "
            "keep what every session needs in memory, and record each change in "
            "the session log.\n"
        )
    return [f"## Thread memory\n\n{memory}\n{notice}"]


def _starred(rows: list[Row]) -> list[str]:
    if not rows:
        return []
    lines = [f"## Starred artifacts ({len(rows)})\n"]
    for row in rows:
        described = f"{_sentence(row.description)} " if row.description else ""
        lines.append(
            f"- {row.label} {_linked(row.title, row.link)} -- "
            f"{described}Read when: {_sentence(row.read_when)}"
        )
    return [*lines, ""]


def _about_and_status(readme: str) -> list[str]:
    """The bold lines above the first heading, then About and Status."""
    header = []
    for line in readme.splitlines():
        if line.startswith("## "):
            break
        if line.startswith("**") and ":" in line:
            header.append(line)
    return [
        "\n".join(header),
        *(f"\n## {name}\n\n{section(readme, name) or '(empty)'}" for name in ("About", "Status")),
    ]


def _todos(rows: list[Row]) -> list[str]:
    tiers = counts(rows)
    started, waiting, backlog = tiers[STARTED], tiers[NEXT], tiers[BACKLOG]
    lines = [
        f"\n## Todos ({started} started, {waiting} next, "
        f"{backlog} backlog, {tiers[PARKED]} parked)\n"
    ]
    lines += [f"- {row.label} {row.state} {_linked(row.title, row.link)}" for row in shown(rows)]
    if not started and not waiting:
        lines.append("- None")
    if not waiting and backlog:
        lines.append(f"\nNext is empty while the backlog holds {backlog}.")
    if waiting > COMFORTABLE:
        lines.append(f"\nNext holds {waiting}, more than five.")
    return lines


def _decisions(rows: list[Row]) -> list[str]:
    lines = [f"\n## Decisions in force ({len(rows)})\n"]
    for row in rows:
        summary = f"\n  {row.summary}" if row.summary else ""
        lines.append(f"- {row.label} {row.state} {_linked(row.title, row.link)}{summary}")
    return lines


def _artifacts(rows: list[Row]) -> list[str]:
    lines = [f"\n## Artifacts ({len(rows)})\n"]
    for row in rows:
        described = f" -- {row.description}" if row.description else ""
        lines.append(f"- {row.label} {_linked(row.title, row.link)}{described}")
    return lines


def _age(name: str) -> tuple[str, str, str]:
    """Sorts session files by the date and time in their names, oldest first.

    A name without a date counts as oldest.
    """
    day: date | None = date_in(name)
    found = DATE_IN_NAME.match(name)
    if day is None or found is None:
        return "", "", name
    time = _TIME_IN_NAME.match(name, found.end())
    return day.isoformat(), time[1] + time[2] if time else "", name


def _below(thread: Thread, folder: str, pattern: str) -> list[str]:
    """The paths in a folder of the thread that match, relative to the folder."""
    key = thread.key(folder)
    if not exists(thread.storage, key):
        return []
    found = thread.storage.glob(pattern, key)
    # A file with the name of the folder matches too, and is not in it.
    return [f.key.removeprefix(f"{key}/") for f in found if f.key.startswith(f"{key}/")]


def _session(thread: Thread, name: str) -> _Session:
    link, file_title = f"./sessions/{name}", name.removesuffix(".md")
    text = text_of(thread.storage, thread.key(f"sessions/{name}"))
    if text is None:
        # Said, so that the session doesn't pass for one that logged nothing.
        return _Session(f"- {_linked(file_title, link)}", _NOT_TEXT, _NOT_TEXT)
    try:
        fields = frontmatter.load(text.encode())
        summary = str(fields.get("summary") or "")
    except Refused:
        fields, summary = {}, _NO_SUMMARY
    title = fields.get("title")
    if isinstance(title, list | dict):
        title = None
    title = " ".join(str(title or "").split()) or file_title
    return _Session(f"- {_linked(title, link)}", split_block(text)[1], summary)


def _full(newest_first: Iterable[_Session]) -> Iterator[_Session]:
    """The sessions to show in full: the newest, then each older one while it fits.

    The first that doesn't fit ends the run, so the full ones are always a recent
    stretch, and this reads no session older than that one.
    """
    left = int(SESSION_BODY_BUDGET * CHARS_PER_TOKEN)
    for i, session in enumerate(newest_first):
        if i and len(session.body) > left:
            return
        left -= len(session.body)
        yield session


def _demoted(body: str) -> str:
    """`body` with every heading two levels down, so none passes for a part of the payload."""
    lines = body.split("\n")
    for i, outside in enumerate(unfenced(body).split("\n")):
        if _HEADING.match(outside):
            hashes = len(lines[i]) - len(lines[i].lstrip("#"))
            lines[i] = "#" * min(6, hashes + 2) + lines[i][hashes:]
    return "\n".join(lines)


def _sessions(thread: Thread) -> list[str]:
    names = sorted(_below(thread, "sessions", "*"), key=_age)
    full = list(_full(_session(thread, name) for name in reversed(names)))[::-1]
    older = names[: len(names) - len(full)]
    summarized = [_session(thread, name) for name in older[-SESSION_SUMMARIES:]]
    lines = [
        f"\n## Recent sessions ({len(full)} in full, {len(summarized)} summarized, "
        f"of {len(names)})\n"
    ]
    # Summaries first, so that the newest session is the last one in the payload.
    for session in summarized:
        summary = f"\n  {session.summary}" if session.summary else ""
        lines.append(f"{session.line}{summary}")
    lines += [f"{session.line}\n\n{_demoted(session.body).strip()}\n" for session in full]
    return lines


def _attachments(thread: Thread) -> list[str]:
    # A folder of attachments counts once.
    names = sorted({path.split("/")[0] for path in _below(thread, "attachments", "**")})
    if not names:
        return []
    listed = (
        ", ".join(names)
        if len(names) <= ATTACHMENT_WINDOW
        else "Not indexed. List `attachments/` when you need one."
    )
    return [f"\n## Attachments ({len(names)})\n", listed]


def _size_notice(chars: int) -> str:
    """What resuming the thread costs, once that is worth knowing."""
    if chars < SIZE_NOTICE:
        return ""
    tokens = _two_figures(int(chars / CHARS_PER_TOKEN))
    return (
        "## Thread size\n\n"
        f"~{tokens:,} tokens per resume. Expensive to open, and every session "
        "pays it. Say so, break it down by section if asked, and leave "
        "splitting or retiring to the user.\n\n"
    )


def resume(thread: Thread) -> str:
    """Everything an agent is given to pick the thread up again, in one text."""
    readme = readme_of(thread.storage, thread.root).content
    assert readme is not None  # `readme_of` refuses a README that isn't text
    artifacts = _rows(thread, "artifacts")
    parts = [
        *_memory(thread),
        *_starred(artifacts["starred"]),
        *_about_and_status(readme),
        *_todos(_rows(thread, "todos")["live"]),
        *_decisions(_rows(thread, "decisions")["live"]),
        *_artifacts(artifacts["live"]),
        *_sessions(thread),
        *_attachments(thread),
    ]
    payload = "\n".join(parts).rstrip() + "\n"
    return _size_notice(len(payload)) + payload
