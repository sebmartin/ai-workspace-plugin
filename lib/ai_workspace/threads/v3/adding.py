"""What the file of a new row must satisfy, and the name of a new file."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

from mddb import Code as StorageCode
from mddb import Documents, Refused

from ai_workspace.threads.v3.indexes import KindIndexes
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import (
    Row,
    check_encodable,
    checked,
    encode_link,
    is_url,
)
from ai_workspace.threads.v3.thread import exists, inside, text_of
from ai_workspace.threads.v3.titles import title_in

# A name longer than this is hard to read in a list and to type again.
MAX_SLUG = 48


@dataclass(frozen=True)
class Prepared:
    """What a new row takes from its file."""

    link: str
    title: str
    text: str | None  # what the caller must still write at `link`
    title_problem: str  # a code


def slugify(text: str) -> str:
    """`text` in kebab-case, for a file name, cut between words if it is long."""
    # Decomposing first keeps the base letter of an accented one.
    plain = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    if len(slug) > MAX_SLUG:
        cut = slug[: MAX_SLUG + 1]
        slug = cut.rsplit("-", 1)[0] if "-" in cut else cut[:MAX_SLUG]
    return slug or "untitled"


def _key(root: str, link: str) -> str:
    return f"{root}/{link.removeprefix('./')}"


def _is_entry_file(docs: Documents, key: str, kind: str) -> bool:
    """Whether what is at the key can be the file of a row of this kind.

    An artifact may be a folder with a document in it. A todo and a decision are
    documents.
    """
    if kind == "artifacts":
        return exists(docs, key)
    try:
        docs.read(key)
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return False
    return True


def _free_link(
    docs: Documents,
    root: str,
    indexes: KindIndexes,
    path: str,
    *,
    new: bool,
    copy_of: Row | None = None,
) -> str:
    """The link of a path that can get a row. `new` says the file is yet to be written.

    The copies of `copy_of` don't count as rows that already have the path.
    """
    link = inside(path)
    # The folder of each kind has the kind's name.
    if not link.startswith(f"./{indexes.kind}/"):
        raise ThreadRefused(Code.WRONG_FOLDER, path=path, folder=indexes.kind)
    # Only for the refusal. The name of a file may end in a space, so it isn't stripped.
    checked("link", link)
    key = _key(root, link)
    # A new file can't take the place of anything, a folder included.
    if new:
        if exists(docs, key):
            raise ThreadRefused(Code.EXISTS, path=link)
    elif not _is_entry_file(docs, key, indexes.kind):
        raise ThreadRefused(Code.MISSING, path=link)
    if entry := indexes.at(link, copy_of=copy_of):
        raise ThreadRefused(
            Code.ALREADY_INDEXED, label=entry.row.label, title=entry.row.title, path=link
        )
    return link


def existing(
    docs: Documents,
    root: str,
    indexes: KindIndexes,
    path: str,
    *,
    copy_of: Row | None = None,
) -> str:
    """The checked link of a file that exists and can get a row.

    `copy_of` is a row that is being pointed at the file.
    """
    return _free_link(docs, root, indexes, path, new=False, copy_of=copy_of)


def _new_link(
    docs: Documents, root: str, indexes: KindIndexes, title: str, today: date
) -> str:
    """A link in the folder of the kind that no file or row has yet."""
    stem = f"./{indexes.kind}/{today:%Y%m%d}-{slugify(title)}"
    link = f"{stem}.md"
    number = 1
    while exists(docs, _key(root, link)) or indexes.at(link):
        number += 1
        link = f"{stem}-{number}.md"
    return link


def prepare(
    docs: Documents,
    root: str,
    indexes: KindIndexes,
    *,
    title: str,
    path: str,
    text: str | None,
    today: date,
) -> Prepared:
    """Check what a new row is made from. Nothing is written.

    A caller gives the path of a file that exists, or the text of a new one, with
    or without a path for it. A todo may give a URL as its path. A title in the
    file or text is taken over the one given, since the next save of the file
    would copy it to the row anyway.
    """
    if not path and text is None:
        raise ThreadRefused(Code.LINK_REQUIRED)
    if text is not None:
        check_encodable("text", text)
    link = ""
    content = text
    if indexes.kind == "todos" and text is None and is_url(path):
        link = encode_link(checked("link", path))
    elif path:
        link = _free_link(docs, root, indexes, path, new=text is not None)
        if text is None:
            content = text_of(docs, _key(root, link))
    found = title_in(content)
    title = found.title or checked("title", title)
    link = link or _new_link(docs, root, indexes, title, today)
    return Prepared(link, title, text, found.problem)
