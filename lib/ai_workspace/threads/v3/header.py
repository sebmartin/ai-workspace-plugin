"""The Parent, Child and Related lines of a README header, as text to text.

Nothing here looks at another thread. A line inside a fenced code block is not a
link line.
"""

import re
from collections.abc import Iterator
from typing import Literal, NamedTuple
from urllib.parse import unquote

from ai_workspace.threads.v3.readme import unfenced
from ai_workspace.threads.v3.table import encode_link

Role = Literal["Parent", "Child", "Related"]

_ROLES: dict[str, Role] = {
    "**Parent Thread**": "Parent",
    "**Child Threads**": "Child",
    "**Related Threads**": "Related",
}
# The text of a link may hold a bracket behind a backslash. The target ends only at
# ASCII whitespace, as in Markdown, so a folder name may hold any other space.
_LINK = re.compile(
    r"\[((?:\\[\[\]]|\\(?![\[\]])|[^\]\\])*)\]"
    r"\(\.\./([^/) \t\n\r\f\v]+)/README\.md\)"
)
_BRACKET = re.compile(r"[\[\]]")
_ESCAPED_BRACKET = re.compile(r"\\([\[\]])")
_SEPARATOR = re.compile(r"[,\u00b7]")
_KEY_LINE = re.compile(r"\*\*[^*]+\*\*:")
# What starts a note. A hyphen needs a space after it, so that a name can hold one.
_NOTE = re.compile(r"[ \t]*(?:[\u2014\u2013][ \t]*|--?[ \t]+)")


class Link(NamedTuple):
    """One item of a link line."""

    role: Role
    name: str | None  # the folder of the linked thread, or None for other text
    text: str  # the link text, or the other text as written
    note: str  # the note after the link without its dash, or ""


def _unlinked(role: Role, text: str) -> list[Link]:
    pieces = (piece.strip() for piece in _SEPARATOR.split(text))
    return [Link(role, None, piece, "") for piece in pieces if piece]


def _thread_name(target: str) -> str | None:
    """The folder that a link target names, or None if it names none."""
    name = unquote(target)
    return None if name in (".", "..") or "/" in name else name


def _links_in(role: Role, value: str) -> list[Link]:
    if not value or value.lower() == "none":
        return []
    found = [(link, name) for link in _LINK.finditer(value) if (name := _thread_name(link[2]))]
    links: list[Link] = []
    at = 0
    for i, (link, name) in enumerate(found):
        links += _unlinked(role, value[at : link.start()])
        at = found[i + 1][0].start() if i + 1 < len(found) else len(value)
        rest = value[link.end() : at]
        note = ""
        # A note runs to the next link, commas and all.
        if dash := _NOTE.match(rest):
            note = rest[dash.end() :].strip(" \t,·")
            rest = ""
        links.append(Link(role, name, _ESCAPED_BRACKET.sub(r"\1", link[1]), note))
        links += _unlinked(role, rest)
    links += _unlinked(role, value[at:])
    return links


def _role_lines(lines: list[str]) -> Iterator[tuple[int, Role]]:
    """Where the link lines of the header are, and which role each one holds."""
    for at, bare in enumerate(unfenced("\n".join(lines)).split("\n")):
        if bare.startswith("## "):
            return
        for prefix, role in _ROLES.items():
            if bare.startswith(prefix):
                yield at, role


def _value(line: str) -> str:
    return line.partition(":")[2].strip()


def _is_empty(value: str) -> bool:
    return value.lower() in ("", "none")


def _with_value(line: str, value: str) -> str:
    """The link line holding `value`.

    Whitespace after the old value is kept, because two spaces end a Markdown line.
    """
    end = line[len(line.rstrip()) :] if _value(line) else ""
    return f"{line.partition(':')[0].rstrip()}: {value}{end}"


def parse_links(text: str) -> list[Link]:
    """The links on the three lines of the header, in the order of the lines."""
    lines = text.split("\n")
    return [
        link
        for at, role in _role_lines(lines)
        for link in _links_in(role, _value(lines[at]))
    ]


def parent_text(text: str) -> str:
    """What the Parent line holds, or "" if it holds nothing but `None`."""
    lines = text.split("\n")
    for at, role in _role_lines(lines):
        if role == "Parent" and not _is_empty(value := _value(lines[at])):
            return value
    return ""


def add_link(text: str, role: Role, name: str) -> str:
    """`text` with a link to the thread `name` on the line of `role`.

    A link that is already there is not added again. A missing line goes after the
    last `**Key**:` line of the header.
    """
    lines = text.split("\n")
    found = [at for at, line_role in _role_lines(lines) if line_role == role]
    if any(link.name == name for at in found for link in _links_in(role, _value(lines[at]))):
        return text
    shown = _BRACKET.sub(r"\\\g<0>", name)
    added = f"[{shown}]({encode_link(f'../{name}/README.md')})"
    if found:
        value = _value(lines[found[0]])
        value = added if _is_empty(value) else f"{value}, {added}"
        lines[found[0]] = _with_value(lines[found[0]], value)
    else:
        prefix = next(prefix for prefix, of in _ROLES.items() if of == role)
        _insert_line(lines, f"{prefix}: {added}")
    return "\n".join(lines)


def _insert_line(lines: list[str], new: str) -> None:
    """Put a new line into the header."""
    keys: list[int] = []
    for at, bare in enumerate(unfenced("\n".join(lines)).split("\n")):
        if bare.startswith("## "):
            break
        if _KEY_LINE.match(bare):
            keys.append(at)
    if keys:
        lines.insert(keys[-1] + 1, new)
    elif lines[0].startswith("# "):
        lines[1:1] = ["", new]
    else:
        lines[0:0] = [new, ""]


def remove_link(text: str, role: Role, name: str | None) -> str:
    """`text` without the link to the thread `name` on the line of `role`.

    A thread has one parent, so for `Parent` the line is cleared whatever it holds.
    """
    lines = text.split("\n")
    for at, line_role in _role_lines(lines):
        value = _value(lines[at])
        if line_role != role or _is_empty(value):
            continue
        left = "" if role == "Parent" else _without(value, name)
        if left != value:
            lines[at] = _with_value(lines[at], left or "None")
    return "\n".join(lines)


def _without(value: str, name: str | None) -> str:
    """The value of a link line without the links to the thread `name`.

    A link takes with it what follows up to the next separator or link, and one
    separator.
    """
    while True:
        links = list(_LINK.finditer(value))
        at = next(
            (i for i, link in enumerate(links) if _thread_name(link[2]) == name), None
        )
        if name is None or at is None:
            return value
        start, end = links[at].span()
        limit = links[at + 1].start() if at + 1 < len(links) else len(value)
        separator = _SEPARATOR.search(value, end, limit)
        before = value[:start]
        after = value[separator.end() if separator else limit :].lstrip()
        if not after:
            before = before.rstrip().removesuffix(",").removesuffix("\u00b7").rstrip()
        value = before + after
