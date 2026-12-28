"""The block of fields at the top of a document, read and rewritten.

The block is the YAML mapping between a first line of `---` and the next line
of `---`. It is found by looking at the lines, and `ruamel.yaml` does all the
YAML. Only the bytes between those two lines are ever replaced.
"""

import codecs
import sys
from collections.abc import Mapping
from io import StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from mddb.interface import Code, Refused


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
    one, and every byte outside it stays as it was.
    """
    found = _find(data)
    if found is not None and found[1] is None:
        raise _refusal("has no closing --- line")
    present = load(data)  # refuses a block that isn't valid YAML
    # Dumping a block can change its layout, so don't when nothing is to change.
    if all(value is None and name not in present for name, value in fields.items()):
        return data

    if found is not None and found[1] is not None:
        start, end = found[0], found[1]
        text = _text(data, start, end)
        yaml = _round_trip()
        mapping = _load(yaml, text)
        kept = ""
        # Nothing but comments, if anything. They stay, and the fields follow.
        if mapping is None and YAML(typ="safe", pure=True).compose(text) is None:
            mapping, kept = CommentedMap(), text
        if isinstance(mapping, CommentedMap):
            for name, value in fields.items():
                if value is None:
                    mapping.pop(name, None)
                else:
                    mapping[name] = _quoted(value)
            block = kept + (_dump(yaml, mapping) if mapping else "")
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
    return data[start:end].decode("utf-8").replace("\r\n", "\n")


def _load(yaml: YAML, text: str) -> Any:
    try:
        return yaml.load(text)
    # ValueError is what an impossible date raises.
    except (YAMLError, ValueError) as error:
        problem = getattr(error, "problem", None) or error
        raise _refusal(f"is not valid YAML: {problem}") from None


def _refusal(why: str) -> Refused:
    return Refused(Code.FRONTMATTER_UNPARSEABLE, f"the frontmatter block {why}")


def _round_trip() -> YAML:
    """A `YAML` that keeps the order, quoting and comments of what it loads."""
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
        return DoubleQuotedScalarString(value)
    if isinstance(value, Mapping):
        # ruamel may sort a plain dict.
        return CommentedMap([(name, _quoted(item)) for name, item in value.items()])
    if isinstance(value, list | tuple):
        return [_quoted(item) for item in value]
    return value
