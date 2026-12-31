"""The parts of a README that a tool writes, as text to text.

A section runs from its `## Name` line to the next `## ` heading, a line of
`---`, or the end of the text. Replacing one leaves the rest of the text as it
was. The text uses `\\n` for its line endings, as storage gives it.

A line inside a fenced code block is never a heading, a rule or a header line.
"""

import re
from collections.abc import Sequence
from datetime import date

from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import Row, encode_link
from ai_workspace.threads.v3.tiers import BACKLOG, NEXT, PARKED, STARTED, counts, shown

MAX_ABOUT_WORDS = 50
MAX_STATUS_ITEMS = 3

_SECTION_END = re.compile(r"(?m)^(?:##[ \t]|---[ \t]*$)")
_INDEXES_LINE = re.compile(r"(?m)^---[ \t]*\n+\*\*Indexes\*\*:")
_FIRST_SECTION = re.compile(r"(?m)^##[ \t]")
_LAST_SESSION = re.compile(r"(?m)^\*\*Last Session\*\*:.*$")
_STARTED_LINE = re.compile(r"(?m)^\*\*Started\*\*:.*$")
# A line of About that would read as a heading or end the section early.
_HEADING_OR_RULE = re.compile(r"#{1,6}[ \t]|---[ \t]*$")
# A line that opens a fenced code block. Backticks take no backtick after them.
_FENCE = re.compile(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})")


def _unfenced(text: str) -> str:
    """`text` with every fenced code block blanked, so positions don't move.

    A fence that is never closed is read as ordinary text. Reading it as a block
    to the end would hide every section below a stray line of backticks.
    """
    lines = text.split("\n")
    at = 0
    while at < len(lines):
        if opened := _FENCE.match(lines[at]):
            mark = opened[1]
            closing = re.compile(rf" {{0,3}}{mark[0]}{{{len(mark)},}}[ \t]*$")
            for end in range(at + 1, len(lines)):
                if closing.match(lines[end]):
                    lines[at : end + 1] = [" " * len(line) for line in lines[at : end + 1]]
                    at = end
                    break
        at += 1
    return "\n".join(lines)


def _spans(text: str, name: str) -> list[tuple[int, int, int]]:
    """`(start, body, end)` of every section called `name`."""
    heading = re.compile(rf"(?m)^##[ \t]+{re.escape(name)}[ \t]*$")
    spans = []
    bare = _unfenced(text)
    for found in heading.finditer(bare):
        after = _SECTION_END.search(bare, found.end())
        spans.append((found.start(), found.end(), after.start() if after else len(text)))
    return spans


def _only_span(text: str, name: str) -> tuple[int, int, int] | None:
    """The one section called `name`, or None. Two or more are refused."""
    spans = _spans(text, name)
    if len(spans) > 1:
        raise ThreadRefused(Code.README_UNREADABLE, heading=name, count=len(spans))
    return spans[0] if spans else None


def section(text: str, name: str) -> str:
    """The body of the first section called `name`, or "" if there is none."""
    spans = _spans(text, name)
    if not spans:
        return ""
    _, body, end = spans[0]
    return text[body:end].strip()


def _replaced(text: str, name: str, body: str) -> str:
    """`text` with the section `name` holding `body`.

    A missing section is added above the line of indexes, or at the end.
    """
    block = f"## {name}\n\n{body}\n"
    span = _only_span(text, name)
    if span:
        start, _, end = span
    else:
        footer = _INDEXES_LINE.search(_unfenced(text))
        start = end = footer.start() if footer else len(text)
        before = text[:start]
        # A blank line goes between the new heading and what is above it.
        block = "\n" * (2 - min(2, len(before) - len(before.rstrip("\n")))) + block
    if end < len(text):
        block += "\n"
    return text[:start] + block + text[end:]


def check_todos(text: str) -> None:
    """Refuse a README that doesn't have exactly one Todos section."""
    count = len(_spans(text, "Todos"))
    if count != 1:
        raise ThreadRefused(Code.README_UNREADABLE, heading="Todos", count=count)


def with_todos(text: str, rows: Sequence[Row]) -> str:
    """`text` with the Todos section generated from the live todos."""
    check_todos(text)
    lines = []
    for heading, tier in (("Started", STARTED), ("Next", NEXT)):
        listed = [
            f"- {row.label} [{row.title}]({encode_link(row.link)})"
            for row in shown(rows)
            if row.state == tier
        ]
        lines += [f"**{heading}**", *(listed or ["- None"]), ""]
    tiers = counts(rows)
    if tiers[BACKLOG] or tiers[PARKED]:
        lines += [
            f"{tiers[BACKLOG]} backlog, {tiers[PARKED]} parked in [todos](./todos-index.md).",
            "",
        ]
    return _replaced(text, "Todos", "\n".join(lines).rstrip("\n"))


def check_status(text: str) -> None:
    """Refuse a README with two Status sections."""
    _only_span(text, "Status")


def with_status(text: str, recently: Sequence[str], up_next: Sequence[str]) -> str:
    """`text` with these items in the Status section."""
    lists = [
        "\n".join([f"**{heading}**", *([f"- {item}" for item in items] or ["- None"])])
        for heading, items in (("Recently", recently), ("Up next", up_next))
    ]
    return _replaced(text, "Status", "\n\n".join(lists))


def checked_items(
    recently: Sequence[str], up_next: Sequence[str]
) -> tuple[list[str], list[str]]:
    """Both Status lists without outer whitespace, if the section can hold them."""
    if not recently:
        raise ThreadRefused(Code.RECENTLY_EMPTY)
    fields = (("recently", recently), ("up_next", up_next))
    for field, items in fields:
        if len(items) > MAX_STATUS_ITEMS:
            raise ThreadRefused(Code.TOO_MANY_ITEMS, field=field, limit=MAX_STATUS_ITEMS)
    checked: dict[str, list[str]] = {}
    for field, items in fields:
        checked[field] = [item.strip() for item in items]
        for item in checked[field]:
            if not item:
                raise ThreadRefused(Code.ITEM_EMPTY, field=field)
            if item.splitlines() != [item]:
                raise ThreadRefused(Code.ITEM_HAS_LINE_BREAK, field=field)
            # A lone surrogate, which a JSON escape can give, would stop the write.
            try:
                item.encode()
            except UnicodeEncodeError:
                reason = "it has text that UTF-8 can't encode"
                raise ThreadRefused(
                    Code.UNREPRESENTABLE, field=field, reason=reason
                ) from None
    return checked["recently"], checked["up_next"]


def checked_about(about: str) -> str:
    """`about` without outer whitespace, if the About section can hold it."""
    about = about.strip()
    if not about:
        raise ThreadRefused(Code.ABOUT_EMPTY)
    words = len(about.split())
    if words > MAX_ABOUT_WORDS:
        raise ThreadRefused(Code.ABOUT_TOO_LONG, limit=MAX_ABOUT_WORDS, words=words)
    lines = about.splitlines()
    # A fence left open could pair with one further down and hide what is between.
    bare = _unfenced("\n".join(lines)).split("\n")
    for line, outside in zip(lines, bare, strict=True):
        if _HEADING_OR_RULE.match(line) or _FENCE.match(outside):
            raise ThreadRefused(Code.ABOUT_UNREPRESENTABLE, line=line)
    return about


def with_about(text: str, about: str) -> str:
    """`text` with `about`, which `checked_about` has passed, as its About section."""
    return _replaced(text, "About", about)


def with_last_session(text: str, day: date) -> str:
    """`text` with `day` on the Last Session line of the header.

    A missing line is added under Started. A header with neither line is left
    as it is.
    """
    line = f"**Last Session**: {day.isoformat()}"
    bare = _unfenced(text)
    first = _FIRST_SECTION.search(bare)
    header_end = first.start() if first else len(text)
    if found := _LAST_SESSION.search(bare, 0, header_end):
        return text[: found.start()] + line + text[found.end() :]
    if found := _STARTED_LINE.search(bare, 0, header_end):
        return text[: found.end()] + "\n" + line + text[found.end() :]
    return text
