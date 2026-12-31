"""The Parent, Child and Related lines of a README header, as text to text.

Nothing here looks at another thread.
"""

import re
from typing import Literal, NamedTuple
from urllib.parse import unquote

Role = Literal["Parent", "Child", "Related"]

_ROLES: dict[str, Role] = {
    "**Parent Thread**": "Parent",
    "**Child Threads**": "Child",
    "**Related Threads**": "Related",
}
_LINK = re.compile(r"\[([^\]]*)\]\(\.\./([^/)\s]+)/README\.md\)")
# What starts a note. A hyphen needs a space after it, so that a name can hold one.
_NOTE = re.compile(r"[ \t]*(?:[\u2014\u2013][ \t]*|--?[ \t]+)")


class Link(NamedTuple):
    """One item of a link line."""

    role: Role
    name: str | None  # the folder of the linked thread, or None for other text
    text: str  # the link text, or the other text as written
    note: str  # the note after the link without its dash, or ""


def _unlinked(role: Role, text: str) -> list[Link]:
    pieces = (piece.strip() for piece in re.split(r"[,·]", text))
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
        links.append(Link(role, name, link[1], note))
        links += _unlinked(role, rest)
    links += _unlinked(role, value[at:])
    return links


def parse_links(text: str) -> list[Link]:
    """The links on the three lines of the header, in the order of the lines."""
    links: list[Link] = []
    for line in text.splitlines():
        if line.startswith("## "):
            break
        for prefix, role in _ROLES.items():
            if line.startswith(prefix):
                links += _links_in(role, line.partition(":")[2].strip())
    return links
