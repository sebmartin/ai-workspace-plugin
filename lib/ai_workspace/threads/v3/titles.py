"""The frontmatter block of a file's text, and the title in it."""

import re
from dataclasses import dataclass

from mddb import Refused, frontmatter

from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import checked

# The lines that open and close a block are the ones `mddb.frontmatter` takes.
_BLOCK = re.compile(r"\A\ufeff?---[ \r]*\n(?:.*\n)*?---[ \r]*(?:\n|\Z)")


@dataclass(frozen=True)
class FileTitle:
    """The title a file gives itself, or why the one it has can't be used."""

    title: str | None
    problem: str = ""  # a code


def split_block(text: str) -> tuple[str, str]:
    """The block with both its `---` lines, and the rest of the text.

    The block is "" when the text has none or it isn't closed.
    """
    found = _BLOCK.match(text)
    end = found.end() if found else 0
    return text[:end], text[end:]


def _cut_at_comment(block: str) -> bool:
    """Whether the `title:` line of the block is unquoted and holds " #".

    YAML reads that as a comment and gives the title without the rest, with no
    error. The parsed fields can't show it, so the line itself is looked at.
    """
    for line in block.split("\n"):
        if line.startswith("title:"):
            written = line.removeprefix("title:").strip()
            return written[:1] not in ("'", '"') and " #" in written
    return False


def title_in(text: str | None) -> FileTitle:
    """The title in the block of a file. `text` is None for a file that isn't text.

    A file without a title, or with a list or a mapping there, has none.
    """
    if text is None:
        return FileTitle(None)
    try:
        value = frontmatter.load(text.encode()).get("title")
    except Refused as refused:
        return FileTitle(None, str(refused.code))
    if value is None or isinstance(value, list | dict) or not str(value).strip():
        return FileTitle(None)
    if _cut_at_comment(split_block(text)[0]):
        return FileTitle(None, "TITLE_UNQUOTED_HASH")
    try:
        return FileTitle(checked("title", str(value)))
    except ThreadRefused:
        return FileTitle(None, str(Code.UNREPRESENTABLE))
