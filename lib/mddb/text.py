r"""Text format: versions, binary detection, line endings, byte order marks, lines.

A document's text uses `\n` inside this package. Its bytes may use `\r\n`
(git on Windows writes that on checkout), so `decode` remembers the ending
it found and `encode` writes it back. A line ends at `\n` only.
"""

import hashlib
from dataclasses import dataclass

SNIFF = 8192
_BOM = "\ufeff"
_BOM_BYTES = _BOM.encode("utf-8")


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

    `None` for a binary document: a zero byte early on, or bytes that are not
    UTF-8. Also `None` when a carriage return sits right before an ending
    (`\r\r\n`): the text could not keep that `\r` and still encode back to the
    same bytes, so the document is refused rather than changed.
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
    normal = text.replace("\r\n", "\n")
    if "\r\n" in normal:
        return None
    return normal, Style(newline, bom)


def encode(text: str, style: Style) -> bytes:
    """The bytes of `text` laid out as `style` says.

    Either ending in `text` is written as `style.newline`. A leading byte order
    mark in `text` is dropped, and one is written only when `style.bom` is set.
    """
    if text.startswith(_BOM):
        text = text[len(_BOM) :]
    body = text.replace("\r\n", "\n")
    if style.newline != "\n":
        body = body.replace("\n", style.newline)
    prefix = _BOM_BYTES if style.bom else b""
    return prefix + body.encode("utf-8")


def lines_of(text: str) -> list[str]:
    r"""The lines of `text`, each keeping its `\n`. Only `\n` ends a line."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines
