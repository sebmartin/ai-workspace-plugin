"""Finding documents: walking a folder, matching names, searching text.

Nothing here takes a lock.
"""

import os
import re
from bisect import bisect_right
from collections.abc import Iterator
from fnmatch import fnmatchcase
from itertools import accumulate
from pathlib import Path

from mddb.interface import Code, GrepLine, Refused
from mddb.keys import Workspaces
from mddb.text import SNIFF, decode, has_early_zero, lines_of

# File types whose extension differs from the type's name, or that have several.
_TYPES = {
    "c": ("c", "h"),
    "cpp": ("cpp", "cc", "cxx", "hpp", "hh", "hxx"),
    "html": ("html", "htm"),
    "js": ("js", "jsx", "mjs", "cjs"),
    "markdown": ("md", "markdown"),
    "md": ("md", "markdown"),
    "py": ("py", "pyi"),
    "python": ("py", "pyi"),
    "ruby": ("rb",),
    "rust": ("rs",),
    "sh": ("sh", "bash", "zsh"),
    "ts": ("ts", "tsx", "mts", "cts"),
    "yaml": ("yaml", "yml"),
}
# Matches a `{a,b}` group that has no other group inside it.
_BRACES = re.compile(r"\{([^{}]*,[^{}]*)\}")


def walk(places: Workspaces, key: str) -> Iterator[tuple[str, Path]]:
    """The documents at and under `key`, in name order, as keys and paths.

    Below `key`, this skips names that start with a dot, `node_modules`, anything
    that can't be read, and every symlink except the `links` folders. If there is
    no document or folder at `key`, the call is refused as `NOT_FOUND`.
    """
    key = places.normalise(key)
    path = places.path(key)
    if path.is_file():
        yield key, path
    elif path.is_dir():
        yield from _walk_folder(places, key, path)
    else:
        raise Refused(Code.NOT_FOUND)


def _walk_folder(places: Workspaces, key: str, folder: Path) -> Iterator[tuple[str, Path]]:
    try:
        with os.scandir(folder) as scan:
            entries = sorted(scan, key=lambda entry: entry.name)
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith(".") or entry.name == "node_modules":
            continue
        child = f"{key}/{entry.name}"
        if (entry.is_symlink() or entry.is_junction()) and not places.is_link(child):
            continue
        try:  # raises if a link loops or leads to a folder that can't be read
            is_folder, is_file = entry.is_dir(), entry.is_file()
        except OSError:
            continue
        if is_folder:
            yield from _walk_folder(places, child, Path(entry.path))
        elif is_file:
            yield child, Path(entry.path)


def matches_glob(relative: str, pattern: str) -> bool:
    """Whether a path with `/` between its parts matches a glob pattern.

    `*`, `?` and `[...]` match within one part, a part of `**` stands for any
    number of parts, and `{a,b}` for either. Case matters.
    """
    parts = relative.split("/")
    return any(_matches_parts(parts, one.split("/")) for one in _expand(pattern))


def _expand(pattern: str) -> Iterator[str]:
    """The patterns that the `{a,b}` groups of `pattern` stand for."""
    group = _BRACES.search(pattern)
    if group is None:
        yield pattern
        return
    for choice in group[1].split(","):
        yield from _expand(pattern[: group.start()] + choice + pattern[group.end() :])


def _matches_parts(parts: list[str], patterns: list[str]) -> bool:
    if not patterns:
        return not parts
    first, rest = patterns[0], patterns[1:]
    if first == "**":
        return any(_matches_parts(parts[skipped:], rest) for skipped in range(len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], first) and _matches_parts(parts[1:], rest)


def matches_type(name: str, type: str) -> bool:
    """Whether a file of this name is of a type, such as `py` or `yaml`."""
    return name.endswith(tuple(f".{extension}" for extension in _TYPES.get(type, (type,))))


def text_at(path: Path) -> str | None:
    """The text of the document at `path`, or None if a search should skip it.

    A search skips binary documents and any that can't be read or no longer
    exist. A document with a zero byte near its start is not read any further,
    because binary files can be very large.
    """
    try:
        with open(path, "rb") as file:
            head = file.read(SNIFF)
            if has_early_zero(head):
                return None
            data = head + file.read()
    except OSError:
        return None
    decoded = decode(data)
    return None if decoded is None else decoded[0]


def grep_text(
    key: str,
    text: str,
    regex: re.Pattern[str],
    *,
    multiline: bool,
    only_matching: bool,
    before: int,
    after: int,
) -> tuple[int, list[GrepLine]]:
    """The number of matching lines in a document, and its `content` entries."""
    lines = [line.removesuffix("\n") for line in lines_of(text)]
    matching: set[int] = set()  # indexes into `lines`
    parts: list[GrepLine] = []  # the matched text, used with `only_matching`
    for first, last, match in _matches(text, lines, regex, multiline):
        matching.update(range(first, last + 1))
        if only_matching and match:
            parts.append(GrepLine(key, first + 1, match, True))
    if only_matching:
        return len(matching), parts
    shown: set[int] = set()
    for index in matching:
        shown.update(range(max(index - before, 0), min(index + after + 1, len(lines))))
    entries = [GrepLine(key, i + 1, lines[i], i in matching) for i in sorted(shown)]
    return len(matching), entries


def _matches(
    text: str, lines: list[str], regex: re.Pattern[str], multiline: bool
) -> Iterator[tuple[int, int, str]]:
    """Yield the first line, last line and matched text of each match.

    Lines are given as indexes into `lines`. Without `multiline`, the pattern is
    run on each line separately.
    """
    if not multiline:
        for index, line in enumerate(lines):
            for match in regex.finditer(line):
                yield index, index, match[0]
        return
    starts = list(accumulate((len(line) + 1 for line in lines), initial=0))[: len(lines)]
    for match in regex.finditer(text):
        # Skip an empty match after the last line break, where there is no line.
        if match.start() == len(text) and (not text or text.endswith("\n")):
            continue
        first = bisect_right(starts, match.start()) - 1
        last = bisect_right(starts, max(match.end() - 1, match.start())) - 1
        yield first, last, match[0]
