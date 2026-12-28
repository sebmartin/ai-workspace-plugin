r"""Text format: versions, binary detection, line endings, byte order marks, lines.

A document's text uses `\n` inside this package. Its bytes may use `\r\n`
(git on Windows writes that on checkout), so `decode` remembers the ending
it found and `encode` writes it back. A line ends at `\n` only. Carriage
returns right before a `\n` belong to the ending, however many there are.
"""

import hashlib
import re
from dataclasses import dataclass

SNIFF = 8192
_BOM = "\ufeff"
_BOM_BYTES = _BOM.encode("utf-8")
# The lookbehind makes a match start only at the first `\r` of a run. Without it,
# the search restarts at every `\r`, which is very slow on a long run of them.
_ENDING = re.compile(r"(?<!\r)\r+\n")


@dataclass(frozen=True)
class Style:
    """How a document's bytes were laid out, so an edit keeps them that way."""

    newline: str = "\n"
    bom: bool = False


def version_of(data: bytes) -> str:
    """The version of a document: the SHA-256 of its exact bytes."""
    return hashlib.sha256(data).hexdigest()


def has_early_zero(head: bytes) -> bool:
    """Whether a zero byte appears in the first `SNIFF` bytes."""
    return b"\0" in head[:SNIFF]


def decode(data: bytes) -> tuple[str, Style] | None:
    r"""The text of a document, with `\n` endings, and how it was laid out.

    Returns `None` for a binary document, which is one with a zero byte near its
    start or with bytes that aren't valid UTF-8.
    """
    if has_early_zero(data):
        return None
    bom = data.startswith(_BOM_BYTES)
    body = data[len(_BOM_BYTES) :] if bom else data
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    first = text.find("\n")
    newline = "\r\n" if first > 0 and text[first - 1] == "\r" else "\n"
    return normalise_newlines(text), Style(newline, bom)


def encode(text: str, style: Style) -> bytes:
    """The bytes of `text`, with the line endings and byte order mark of `style`.

    Any ending in `text` is written as `style.newline`. A leading byte order
    mark in `text` is dropped, and one is written only when `style.bom` is set.
    """
    if text.startswith(_BOM):
        text = text[len(_BOM) :]
    body = normalise_newlines(text)
    if style.newline != "\n":
        body = body.replace("\n", style.newline)
    prefix = _BOM_BYTES if style.bom else b""
    return prefix + body.encode("utf-8")


def normalise_newlines(text: str) -> str:
    r"""`text` with `\n` endings."""
    return _ENDING.sub("\n", text)


def lines_of(text: str) -> list[str]:
    r"""The lines of `text`, each keeping its `\n`. Only `\n` ends a line."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines
