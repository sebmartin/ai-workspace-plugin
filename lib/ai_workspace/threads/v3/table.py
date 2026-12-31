"""The index files of a thread, and one table to and from text.

An index is a Markdown table with one row per entry. Reading is strict, because
a line that isn't understood would be dropped by the next write.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote, unquote

from ai_workspace.threads.v3.refusal import Code, ThreadRefused

Kind = Literal["todos", "decisions", "artifacts", "sessions"]
Place = Literal["live", "starred", "retired"]

KINDS: tuple[Kind, ...] = ("todos", "decisions", "artifacts", "sessions")
PREFIXES: dict[Kind, str] = {"todos": "T", "decisions": "D", "artifacts": "A", "sessions": "S"}
LIVE_STATES: dict[Kind, tuple[str, ...]] = {
    "todos": ("started", "next", "backlog", "parked"),
    "decisions": ("proposed", "partially-locked", "locked"),
    "artifacts": (),
    "sessions": (),
}
RETIRED_STATES: dict[Kind, tuple[str, ...]] = {
    "todos": ("done", "dropped"),
    "decisions": ("superseded", "withdrawn"),
    "artifacts": ("superseded", "stale"),
    "sessions": (),
}


@dataclass(frozen=True)
class IndexFile:
    """One index file of a thread and the columns it must have."""

    name: str
    kind: Kind
    place: Place
    columns: tuple[str, ...]


_TODO = ("#", "State", "Todo", "Added")
_DECISION = ("#", "State", "Decision", "Summary", "Added")

# The files of a kind are in the order that decides which row counts when an
# entry is in two of them.
INDEX_FILES: tuple[IndexFile, ...] = (
    IndexFile("todos-index.md", "todos", "live", _TODO),
    IndexFile("todos-retired.md", "todos", "retired", _TODO),
    IndexFile("decisions-index.md", "decisions", "live", _DECISION),
    IndexFile("decisions-retired.md", "decisions", "retired", _DECISION),
    IndexFile("artifacts-starred.md", "artifacts", "starred",
              ("#", "Artifact", "Description", "Read when", "Added")),
    IndexFile("artifacts-index.md", "artifacts", "live",
              ("#", "Artifact", "Description", "Added")),
    IndexFile("artifacts-retired.md", "artifacts", "retired",
              ("#", "State", "Artifact", "Description", "Added")),
    IndexFile("sessions-index.md", "sessions", "live", ("#", "Session", "Date")),
)


def files_of(kind: Kind) -> tuple[IndexFile, ...]:
    """The index files of a kind: starred, live, then retired."""
    return tuple(f for f in INDEX_FILES if f.kind == kind)


@dataclass(frozen=True)
class Row:
    """One entry. A field its file has no column for is empty."""

    label: str
    title: str
    link: str  # a URL as written, or a path starting with ./ and not encoded
    state: str = ""
    summary: str = ""
    description: str = ""
    read_when: str = ""
    added: str = ""
    extra: Mapping[str, str] = field(default_factory=dict)  # unknown columns, by name


@dataclass(frozen=True)
class Table:
    """The header and rows of an index file."""

    columns: tuple[str, ...]
    rows: tuple[Row, ...]


# The column that holds the linked title, and those that hold a field of a Row.
_TITLE_COLUMNS = ("Todo", "Decision", "Artifact", "Session")
_FIELDS = {
    "State": "state",
    "Summary": "summary",
    "Description": "description",
    "Read when": "read_when",
    "Added": "added",
    "Date": "added",
}

_DASHES = re.compile(r":?-+:?")
_FILE_LINK_UNSAFE = re.compile(r"[ \t()|%#?\\]")
_URL_UNSAFE = re.compile(r"[ ()|]")
# Markdown reads these at the end of a link as a tooltip.
_TOOLTIP = re.compile(r"""[ \t](?:".*"|'.*'|\(.*\))$""")


def is_url(link: str) -> bool:
    return link.lower().startswith(("http://", "https://"))


def encode_link(link: str) -> str:
    """The link as it is written in a cell, with what would break it encoded."""
    unsafe = _URL_UNSAFE if is_url(link) else _FILE_LINK_UNSAFE
    # A file name may end in what `strip` removes, such as a no-break space, and
    # a link that does so as written is refused.
    end = len(link.rstrip())
    body = unsafe.sub(lambda found: f"%{ord(found[0]):02X}", link[:end])
    return body + quote(link[end:], safe="")


def decode_link(cell: str) -> str:
    """The link a cell holds. A URL is left as it is.

    A file link whose escapes aren't UTF-8 raises `UnicodeDecodeError`.
    """
    return cell if is_url(cell) else unquote(cell, errors="strict")


def check_encodable(field: str, value: str) -> None:
    """Refuse text that would stop the write it is part of.

    A lone surrogate, which a JSON escape can give, has no UTF-8 form.
    """
    try:
        value.encode()
    except UnicodeEncodeError:
        reason = "it has text that UTF-8 can't encode"
        raise ThreadRefused(Code.UNREPRESENTABLE, field=field, reason=reason) from None


def checked(field: str, value: str) -> str:
    """`value` without outer whitespace, if a cell can hold it as `field`."""
    check_encodable(field, value)
    if value and value.splitlines() != [value]:
        reason = "it has a line break"
    elif field != "link" and "|" in value:
        reason = "it has a |"
    elif field == "title" and not value.strip():
        reason = "it is empty"
    else:
        return value.strip()
    raise ThreadRefused(Code.UNREPRESENTABLE, field=field, reason=reason)


def _cells(line: str) -> list[str] | None:
    """The cells of a table line, or None if the line isn't one."""
    line = line.strip()
    if len(line) < 2 or line[0] != "|" or line[-1] != "|":
        return None
    return [cell.strip() for cell in line[1:-1].split("|")]


def _header(file: IndexFile, header: str, below: str) -> tuple[str, ...] | None:
    """The column names, or None if this isn't a header the file can be read by."""
    columns = _cells(header)
    dashes = _cells(below)
    if (
        columns is None
        or dashes is None
        or not all(_DASHES.fullmatch(cell) for cell in dashes)
        # One of the two cells of a repeated name would be lost.
        or len(set(columns)) != len(columns)
        or not set(file.columns) <= set(columns)
    ):
        return None
    return tuple(columns)


def _moves_when_encoded(written: str) -> bool:
    """Whether encoding a hand-typed link would make it lead somewhere else.

    Spaces and parentheses in an address or a file name can be encoded without
    harm. The rest of what Markdown allows after a destination can't.
    """
    if written != written.strip() or _TOOLTIP.search(written):
        return True
    # Parentheses that aren't in pairs mean the link ended before the cell did.
    depth = 0
    for character in written:
        depth += {"(": 1, ")": -1}.get(character, 0)
        if depth < 0:
            return True
    if depth:
        return True
    # A fragment or a query of a file link, and a Markdown escape.
    meaningful = r"\\[()]" if is_url(written) else r"[#?\\]"
    return re.search(meaningful, written) is not None


def _row(file: IndexFile, columns: tuple[str, ...], line: str) -> Row | None:
    """The entry a line holds, or None if it can't be read whole."""
    cells = _cells(line)
    if cells is None or len(cells) > len(columns):
        return None
    values = dict.fromkeys(columns, "") | dict(zip(columns, cells, strict=False))
    fields: dict[str, str] = {}
    extra: dict[str, str] = {}
    linked = ""
    for column, value in values.items():
        if column == "#":
            fields["label"] = value
        elif column not in file.columns:
            extra[column] = value
        elif column in _TITLE_COLUMNS:
            linked = value
        else:
            fields[_FIELDS[column]] = value

    if not re.fullmatch(f"{PREFIXES[file.kind]}[1-9][0-9]*", fields["label"]):
        return None
    if "State" in file.columns:
        states = RETIRED_STATES if file.place == "retired" else LIVE_STATES
        if fields["state"] not in states[file.kind]:
            return None
    cut = linked.rfind("](")
    if not linked.startswith("[") or not linked.endswith(")") or cut < 0:
        return None
    written = linked[cut + 2 : -1]
    if _moves_when_encoded(written):
        return None
    try:
        link = decode_link(written)
    except UnicodeDecodeError:
        return None
    # An encoded line break would be written back as a real one.
    if not (is_url(link) or link.startswith("./")) or link.splitlines() != [link]:
        return None
    return Row(title=linked[1:cut], link=link, extra=extra, **fields)


def parse(file: IndexFile, text: str | None) -> Table:
    """The table in the text of `file`. `text` is None for a file that isn't text.

    Refused with `INDEX_UNREADABLE`, listing every line that can't be kept.
    """
    lines = [] if text is None else text.splitlines()
    numbered = [(number, line) for number, line in enumerate(lines, 1) if line.strip()]
    start = next(
        (i for i, (_, line) in enumerate(numbered) if line.strip().startswith("|")), None
    )
    columns = None
    bad = dict(numbered[:start])  # text above the table, or all of it if there is none
    rows: list[Row] = []
    if start is not None:
        number, header = numbered[start]
        columns = _header(file, header, lines[number] if number < len(lines) else "")
        if columns is None:
            bad[number] = header
        else:
            seen: dict[str, int] = {}
            for number, line in numbered[start + 2 :]:
                row = _row(file, columns, line)
                if row is None:
                    bad[number] = line
                    continue
                first = seen.setdefault(row.label, number)
                if first != number:
                    bad[first] = lines[first - 1]
                    bad[number] = line
                rows.append(row)
    if columns is None or bad:
        raise ThreadRefused(Code.INDEX_UNREADABLE, file=file.name, lines=sorted(bad.items()))
    return Table(columns, tuple(rows))


def _line(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |\n"


def _cell(file: IndexFile, row: Row, column: str) -> str:
    if column == "#":
        return row.label
    if column not in file.columns:
        return row.extra.get(column, "")
    if column in _TITLE_COLUMNS:
        return f"[{row.title}]({encode_link(row.link)})"
    return getattr(row, _FIELDS[column])


def lost_column(file: IndexFile, row: Row) -> str:
    """A column of `row` whose cell `file` couldn't keep, or "" if there is none.

    A column that someone added to one index may have the name of a column that
    `file` needs, and then the field of the row is written in its place.
    """
    for column, cell in row.extra.items():
        if cell and column in file.columns and cell != _cell(file, row, column):
            return column
    return ""


def render(file: IndexFile, table: Table) -> str:
    """The text of `file` holding `table`, in the table's own columns."""
    header = _line(list(table.columns)) + "|---" * len(table.columns) + "|\n"
    return header + "".join(
        _line([_cell(file, row, column) for column in table.columns]) for row in table.rows
    )


def empty(file: IndexFile) -> str:
    """The text of `file` with no entries."""
    return render(file, Table(file.columns, ()))
