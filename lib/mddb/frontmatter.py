"""The block of fields at the top of a document, read and rewritten.

The block is the YAML mapping between a first line of `---` and the next line
of `---`. This module finds those two lines itself and leaves all reading and
writing of YAML to `ruamel.yaml`. It only ever replaces the bytes between the
two lines.
"""

import codecs
import copy
import sys
from collections.abc import Mapping, Set
from io import StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, comment_attrib, merge_attrib
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from mddb.interface import Code, Refused
from mddb.text import normalise_newlines


def load(data: bytes) -> dict[str, Any]:
    """The fields of a document, as plain Python values.

    The result is empty if there is no block, if the block has no closing line,
    or if it isn't a mapping. A block that isn't valid YAML is refused as
    `FRONTMATTER_UNPARSEABLE`.
    """
    found = _find(data)
    if found is None or found[1] is None:
        return {}
    value = _load(YAML(typ="safe", pure=True), _text(data, found[0], found[1]))
    return value if isinstance(value, dict) else {}


def update(data: bytes, fields: Mapping[str, Any], newline: str) -> bytes:
    """Return the document with `fields` set. A field given as `None` is removed.

    The block is written with `newline` line endings. A document without a block
    gets one. Every byte outside the block stays the same. `ruamel.yaml` decides
    where comments go, so some may be moved or lost. If the block can't be
    rewritten without changing another field, the call is refused as
    `FRONTMATTER_UNPARSEABLE`.
    """
    found = _find(data)
    if found is not None and found[1] is None:
        raise _refusal("has no closing --- line")
    # Both of these raise on bad input, before any part of the block is changed:
    # `load` for invalid YAML, and `_quoted` for text that UTF-8 can't encode.
    present = load(data)
    given = _quoted(fields)
    # Rewriting the block can shift the layout of other fields. If no field would
    # change, return the document as it was.
    if all(value is None and name not in present for name, value in fields.items()):
        return data

    if found is not None and found[1] is not None:
        start, end = found[0], found[1]
        text = _text(data, start, end)
        yaml = _round_trip()
        mapping = _load(yaml, text)
        # The block is empty or holds only comments, so start from no fields.
        if mapping is None and YAML(typ="safe", pure=True).compose(text) is None:
            mapping = CommentedMap()
        if isinstance(mapping, CommentedMap):
            removed = {name for name, value in given.items() if value is None}
            # `parts` are the mappings that a `<<` merge key pulls in. Older
            # releases of ruamel.yaml store each one as (position, mapping).
            parts = [
                part[1] if isinstance(part, tuple) else part
                for part in getattr(mapping, merge_attrib, [])
            ]
            merged = any(name in part for part in parts for name in removed)
            for name, value in given.items():
                if value is None:
                    mapping.pop(name, None)
                else:
                    mapping[name] = value
            # The merge key would still supply a removed field. Replace the merge
            # key with the fields themselves, leaving out the removed ones.
            if merged:
                flat = CommentedMap(
                    [(name, mapping[name]) for name in mapping if name not in removed]
                )
                setattr(flat, comment_attrib, mapping.ca)
                mapping = flat
            block = _checked(yaml, mapping, present, given.keys())
            return data[:start] + block.replace("\n", newline).encode() + data[end:]

    mark = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    block = render(fields).replace("\n", newline).encode()
    return mark + block + data[len(mark) :]


def render(fields: Mapping[str, Any]) -> str:
    r"""A block for a new document, with `\n` endings.

    The result is empty when no field has a value.
    """
    mapping = _quoted({name: value for name, value in fields.items() if value is not None})
    return f"---\n{_dump(_round_trip(), mapping)}---\n" if mapping else ""


def _find(data: bytes) -> tuple[int, int | None] | None:
    """Find where the text between the `---` lines starts and ends in `data`.

    Returns None if the first line isn't `---`. The end is None if the block has
    no closing line.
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
    r"""The text of a block, with `\n` endings."""
    return normalise_newlines(data[start:end].decode("utf-8"))


def _checked(yaml: YAML, mapping: CommentedMap, present: dict[str, Any], given: Set[str]) -> str:
    """Write `mapping` as a block, and check that only the `given` fields changed.

    `ruamel.yaml` fails to write some unusual blocks, writes them as invalid
    YAML, or changes a value on the way. The call is refused in those cases.
    """
    try:
        block = _dump(yaml, mapping) if mapping else ""
        value = YAML(typ="safe", pure=True).load(block)
    except Exception:  # ruamel.yaml raises many types, as `_load` explains
        pass
    else:
        after = value if isinstance(value, dict) else {}
        others = [{n: v for n, v in f.items() if n not in given} for f in (present, after)]
        # The block must end with a newline. Without one, the closing `---` would
        # end up on the same line as the last field.
        if (not block or block.endswith("\n")) and _same(*others):
            return block
    raise _refusal("can't be rewritten without changing other fields")


def _same(first: Any, second: Any) -> bool:
    """Whether two loaded values are equal.

    `==` isn't enough here. YAML aliases can make a list or mapping appear many
    times, or contain itself, and `==` would then take very long or never finish.
    This compares each pair of lists or mappings only once.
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
        elif one != other and (one == one or other == other):  # NaN != NaN
            return False
    return True


def _load(yaml: YAML, text: str) -> Any:
    try:
        return yaml.load(text)
    # ruamel.yaml doesn't only raise YAMLError. An impossible date raises
    # ValueError, and some badly tagged values raise KeyError or IndexError.
    except Exception as error:
        problem = getattr(error, "problem", None) or error
        raise _refusal(f"is not valid YAML: {problem}") from None


def _refusal(why: str) -> Refused:
    return Refused(Code.FRONTMATTER_UNPARSEABLE, f"the frontmatter block {why}")


def _round_trip() -> YAML:
    """A `YAML` that keeps the order, the quoting and most comments of what it loads."""
    yaml = YAML()  # not shared between calls, because an instance isn't thread-safe
    yaml.preserve_quotes = True
    yaml.width = sys.maxsize  # no line wrapping
    return yaml


def _dump(yaml: YAML, mapping: CommentedMap) -> str:
    stream = StringIO()
    yaml.dump(mapping, stream)
    return stream.getvalue()


def _quoted(value: Any) -> Any:
    """Copy `value` so that its text is written in quotes and its mappings keep their order.

    `encode` is called only for its error. Without it, `ruamel.yaml` would write
    text that UTF-8 can't encode as an escape sequence, and nobody would notice.
    """
    if isinstance(value, str):
        value.encode()
        return DoubleQuotedScalarString(value)
    if isinstance(value, Mapping):
        # A plain dict isn't used, because ruamel.yaml may sort its fields.
        for name in value:
            if isinstance(name, str):
                name.encode()
        return CommentedMap([(name, _quoted(item)) for name, item in value.items()])
    if isinstance(value, list | tuple):
        return [_quoted(item) for item in value]
    if isinstance(value, set):
        return {copy.copy(item) for item in value}
    # If one object, such as a date, is used for two fields, ruamel.yaml writes the
    # second as an alias of the first. Copying it makes both be written in full.
    return copy.copy(value)
