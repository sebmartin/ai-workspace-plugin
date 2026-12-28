"""The block of fields at the top of a document, read and rewritten.

The block is the YAML mapping between a first line of `---` and the next line
of `---`. It is found by looking at the lines, and `ruamel.yaml` does all the
YAML. Only the bytes between those two lines are ever replaced.
"""

import codecs
import copy
import sys
from collections import Counter
from collections.abc import Mapping, Set
from io import StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, comment_attrib, merge_attrib
from ruamel.yaml.scalarstring import (
    DoubleQuotedScalarString,
    FoldedScalarString,
    LiteralScalarString,
)

from mddb.interface import Code, Refused
from mddb.text import normalise_newlines


def load(data: bytes) -> dict[str, Any]:
    """The fields of a document, as plain Python values.

    Empty if there is no block, or it has no closing line or isn't a
    mapping. A block that isn't valid YAML is `FRONTMATTER_UNPARSEABLE`.
    """
    found = _find(data)
    if found is None or found[1] is None:
        return {}
    value = _load(YAML(typ="safe", pure=True), _text(data, found[0], found[1]))
    return value if isinstance(value, dict) else {}


def update(data: bytes, fields: Mapping[str, Any], newline: str) -> bytes:
    """The document with `fields` set, and those given as `None` removed.

    The block is written with `newline` endings. A document that has none gets
    one, and every byte outside it stays as it was. A comment on a line of its
    own stays in the block whichever fields change. A block that can't be
    rewritten without changing another field is `FRONTMATTER_UNPARSEABLE`.
    """
    found = _find(data)
    if found is not None and found[1] is None:
        raise _refusal("has no closing --- line")
    present = load(data)  # refuses a block that isn't valid YAML
    given = _quoted(fields)  # raises for text that can't be written, before anything is
    # Dumping a block can change its layout, so don't when nothing is to change.
    if all(value is None and name not in present for name, value in fields.items()):
        return data

    if found is not None and found[1] is not None:
        start, end = found[0], found[1]
        text = _text(data, start, end)
        # Dumping can move an indented comment to under block text, where it
        # would be part of the value.
        if "|" in text or ">" in text:
            text = _outdent_comments(text)
        yaml = _round_trip()
        mapping = _load(yaml, text)
        kept = ""
        # Nothing but comments, if anything. They stay, and the fields follow.
        if mapping is None and YAML(typ="safe", pure=True).compose(text) is None:
            mapping, kept = CommentedMap(), text
        if isinstance(mapping, CommentedMap):
            # The line each field starts on, taken before any of them goes.
            starts = _starts(mapping)
            removed = {name for name, value in given.items() if value is None}
            # Older releases of ruamel.yaml give each part with its position.
            parts = [
                part[1] if isinstance(part, tuple) else part
                for part in getattr(mapping, merge_attrib, [])
            ]
            merged = any(name in part for part in parts for name in removed)
            for name, value in given.items():
                _detach_comments(mapping, name, value)
                if value is None:
                    mapping.pop(name, None)
                else:
                    mapping[name] = value
            # A `<<` merge key still supplies it, so write the fields out in its place.
            if merged:
                flat = CommentedMap(
                    [(name, mapping[name]) for name in mapping if name not in removed]
                )
                setattr(flat, comment_attrib, mapping.ca)
                mapping = flat
            block = kept + (_dump(yaml, mapping) if mapping else "")
            block = _checked(text, block, starts, present, given.keys())
            return data[:start] + block.replace("\n", newline).encode() + data[end:]

    mark = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    block = render(fields).replace("\n", newline).encode()
    return mark + block + data[len(mark) :]


def render(fields: Mapping[str, Any]) -> str:
    r"""A block for a new document, with `\n` endings.

    Empty when no field has a value.
    """
    mapping = _quoted({name: value for name, value in fields.items() if value is not None})
    return f"---\n{_dump(_round_trip(), mapping)}---\n" if mapping else ""


def _find(data: bytes) -> tuple[int, int | None] | None:
    """Where the text between the `---` lines starts and ends in `data`.

    None if the first line isn't `---`. The end is None if no line closes the
    block.
    """
    offset = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
    start = None
    for line in data[offset:].split(b"\n"):
        if line.rstrip(b" \r") == b"---":
            if start is not None:
                return start, offset
            start = offset + len(line) + 1
        elif start is None:
            return None
        offset += len(line) + 1
    return None if start is None else (start, None)


def _text(data: bytes, start: int, end: int) -> str:
    r"""The text of a block, with `\n` endings, so comments keep no `\r`."""
    return normalise_newlines(data[start:end].decode("utf-8"))


def _starts(mapping: CommentedMap) -> dict[Any, int]:
    """The line each field of a loaded mapping starts on."""
    return {name: at[0] for name, at in (mapping.lc.data or {}).items()}


def _detach_comments(mapping: CommentedMap, name: Any, value: Any) -> None:
    """Take the comments off a field that is about to change.

    Dumping them around a different value can fail, or write a block that isn't
    valid YAML. `_keep_comments` puts the lines back. A comment at the end of a
    line stays where one plain value replaces another.
    """
    entry = mapping.ca.items.pop(name, None)
    if entry is None or value is None or isinstance(value, list | dict):
        return
    token = entry[2]
    # After block text, the token is a comment from a line below it, not one of this line's.
    block_text = isinstance(mapping[name], LiteralScalarString | FoldedScalarString)
    if (
        token
        and token.value.startswith("#")
        and not (block_text or isinstance(mapping[name], list | dict))
    ):
        token.value = token.value.split("\n")[0] + "\n"
        mapping.ca.items[name] = [None, None, token, None]


def _comment_lines(text: str) -> list[str | None]:
    """For each line of a block, its comment if it holds nothing else.

    A line that starts with `#` can also be part of a value. To tell, each one
    is marked and the block loaded: a mark that comes back is in a value.
    """
    lines = text.split("\n")
    marks = {n: f"#~{n}~" for n, line in enumerate(lines) if line.lstrip().startswith("#")}
    marked = [
        line.replace("#", marks[n], 1) if n in marks else line for n, line in enumerate(lines)
    ]
    values = "\n".join(_strings(YAML(typ="safe", pure=True).load("\n".join(marked))))
    return [
        line.strip() if n in marks and marks[n] not in values else None
        for n, line in enumerate(lines)
    ]


def _strings(value: Any) -> set[str]:
    """The text anywhere in a loaded value.

    Each list and mapping is looked into once: aliases repeat them, and writing
    them all out can take exponentially long.
    """
    found: set[str] = set()
    seen: set[int] = set()
    waiting = [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            found.add(item)
        elif isinstance(item, dict | list | tuple | set) and id(item) not in seen:
            seen.add(id(item))
            waiting.extend(item)
            if isinstance(item, dict):
                waiting.extend(item.values())
    return found


def _outdent_comments(text: str) -> str:
    """A block with its comment lines moved to the start of the line."""
    lines = zip(text.split("\n"), _comment_lines(text), strict=True)
    return "\n".join(line if comment is None else comment for line, comment in lines)


def _keep_comments(old: str, new: str, starts: dict[Any, int]) -> str:
    """`new` with the comment lines of `old` that dumping it lost.

    `ruamel.yaml` ties a comment to what comes before it, so changing that
    drops the comment. Each one goes back above the first field that followed it
    and is still there, or at the end.
    """
    remaining = Counter(_comment_lines(new))
    lost: list[tuple[int, str]] = []
    for number, comment in enumerate(_comment_lines(old)):
        if comment is None:
            continue
        if remaining[comment]:
            remaining[comment] -= 1
        else:
            lost.append((number, comment))
    if not lost:
        return new

    lines = new.split("\n")
    now = _starts(_round_trip().load(new) or CommentedMap())
    above: dict[int, list[str]] = {}
    for number, comment in lost:
        following = (now[n] for n, line in starts.items() if line > number and n in now)
        # With no indent, so it can't become part of a block of text above it.
        above.setdefault(next(following, len(lines) - 1), []).append(comment)
    for index in sorted(above, reverse=True):
        lines[index:index] = above[index]
    return "\n".join(lines)


def _checked(
    old: str, new: str, starts: dict[Any, int], present: dict[str, Any], given: Set[str]
) -> str:
    """`new` with the comments of `old`, if no field outside `given` changed.

    `ruamel.yaml` can dump some blocks with other values, or as invalid YAML.
    """
    try:
        block = _keep_comments(old, new, starts)
        value = YAML(typ="safe", pure=True).load(block)
    except Exception:  # as in `_load`
        value, block = None, None
    if block is not None:
        after = value if isinstance(value, dict) else {}
        others = [{n: v for n, v in f.items() if n not in given} for f in (present, after)]
        if _same(*others):
            return block
    raise _refusal("can't be rewritten without changing other fields")


def _same(first: Any, second: Any) -> bool:
    """Whether two loaded values are alike.

    Each pair of lists or mappings is compared once, since aliases repeat them
    and can make them hold themselves, which `==` can't cope with.
    """
    seen: set[tuple[int, int]] = set()
    waiting = [(first, second)]
    while waiting:
        one, other = waiting.pop()
        if type(one) is not type(other):
            return False
        if isinstance(one, dict | list | tuple):
            if (id(one), id(other)) in seen:
                continue
            seen.add((id(one), id(other)))
            if len(one) != len(other):
                return False
            if isinstance(one, dict):
                if one.keys() != other.keys():
                    return False
                waiting.extend((item, other[name]) for name, item in one.items())
            else:
                waiting.extend(zip(one, other, strict=True))
        elif one != other and (one == one or other == other):  # NaN isn't itself
            return False
    return True


def _load(yaml: YAML, text: str) -> Any:
    try:
        return yaml.load(text)
    # Not only YAMLError: an impossible date raises ValueError, and some bad
    # tagged values raise KeyError or IndexError.
    except Exception as error:
        problem = getattr(error, "problem", None) or error
        raise _refusal(f"is not valid YAML: {problem}") from None


def _refusal(why: str) -> Refused:
    return Refused(Code.FRONTMATTER_UNPARSEABLE, f"the frontmatter block {why}")


def _round_trip() -> YAML:
    """A `YAML` that keeps the order and quoting of what it loads, and most comments."""
    yaml = YAML()  # one for each call: an instance isn't safe across threads
    yaml.preserve_quotes = True
    yaml.width = sys.maxsize  # no line wrapping
    return yaml


def _dump(yaml: YAML, mapping: CommentedMap) -> str:
    stream = StringIO()
    yaml.dump(mapping, stream)
    return stream.getvalue()


def _quoted(value: Any) -> Any:
    """`value` with its text marked to be quoted, and its mappings in order."""
    if isinstance(value, str):
        value.encode()  # a lone surrogate would be written as an escape, unnoticed
        return DoubleQuotedScalarString(value)
    if isinstance(value, Mapping):
        # ruamel may sort a plain dict.
        for name in value:
            if isinstance(name, str):
                name.encode()
        return CommentedMap([(name, _quoted(item)) for name, item in value.items()])
    if isinstance(value, list | tuple):
        return [_quoted(item) for item in value]
    if isinstance(value, set):
        return {copy.copy(item) for item in value}
    # ruamel writes one object found twice, such as a date, as an anchor and an alias.
    return copy.copy(value)
