"""Saving a session: its file, its row in `sessions-index` and the README.

One file holds one session. A save onto a file that exists takes that file's
version, and every save takes the README's, so the caller has been shown what it
is about to replace.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime

from mddb import Code as StorageCode
from mddb import Document, Documents, Refused, frontmatter

from ai_workspace.threads.v3.adding import slugify
from ai_workspace.threads.v3.indexes import Entry, KindIndexes
from ai_workspace.threads.v3.readme import (
    check_status,
    checked_items,
    with_last_session,
    with_status,
)
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import Row, check_encodable, checked
from ai_workspace.threads.v3.thread import README, Thread, exists, inside, readme_of
from ai_workspace.threads.v3.titles import split_block

_INDEX = "sessions-index.md"
_FOLDER = "./sessions/"
# The date a file name starts with, with or without dashes.
DATE_IN_NAME = re.compile(r"(\d{4})-?(\d{2})-?(\d{2})")


@dataclass(frozen=True)
class Saved:
    """What a save wrote."""

    entry: Entry
    path: str
    version: str  # of the session file
    readme_version: str
    fields_lost: bool  # the old frontmatter block couldn't be kept


def _todays(docs: Documents, thread: Thread, slug: str, now: datetime) -> str:
    """The link of the latest file of this session started today, or ""."""
    folder = thread.key(_FOLDER.rstrip("/"))
    if not exists(docs, folder):
        return ""
    name = re.compile(rf"{now:%Y%m%d}-\d{{4}}-{re.escape(slug)}\.md")
    keys = (found.key.removeprefix(f"{folder}/") for found in docs.glob("**", folder))
    latest = max(filter(name.fullmatch, keys), default="")
    return f"{_FOLDER}{latest}" if latest else ""


def _document(docs: Documents, key: str) -> Document | None:
    try:
        return docs.read(key)
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return None


def date_in(link: str) -> date | None:
    """The date at the start of the name of a session file, if it has one."""
    found = DATE_IN_NAME.match(link.rsplit("/", 1)[-1])
    if not found:
        return None
    try:
        return date(*map(int, found.groups()))
    except ValueError:
        return None


def _new_block(fields: dict[str, str], day: date | None) -> str:
    """A block holding `fields`, with `day` as its date under the title."""
    return frontmatter.render({"title": fields["title"], "date": day} | fields)


def _updated_block(
    text: str, fields: dict[str, str], day: date | None
) -> tuple[str, bool]:
    """The block of a session file that holds `text`, with `fields` set.

    `day` is the date for a block that has none. True means that the old block
    couldn't be kept, and the new one holds only what is given here.
    """
    block = split_block(text)[0]
    try:
        # Without a block the whole text is given, so that one which is never
        # closed is refused.
        data = (block or text).encode()
        dated = {"date": day} if day and frontmatter.load(data).get("date") is None else {}
        new = frontmatter.update(data, fields | dated, "\n").decode()
    except Refused:
        pass
    else:
        updated = split_block(new)[0]
        # A block that isn't a mapping is left below a new one, and is lost.
        if not block or updated == new:
            return updated, False
    return _new_block(fields, day), True


def save_session(
    thread: Thread,
    *,
    slug: str,
    title: str,
    summary: str,
    keywords: str,
    body: str,
    recently: Sequence[str],
    up_next: Sequence[str],
    readme_version: str,
    path: str = "",
    version: str | None = None,
    now: datetime | None = None,
) -> Saved:
    """Write the log of a session, and the Status and Last Session of the README.

    The first save gives no `path`, and makes a new file named for `slug`. A
    later one gives the `path` and `version` that the save before it returned,
    and `body` is then the whole log, which takes the place of the old one.
    """
    now = now or datetime.now()
    with thread.changing(_INDEX, README) as docs:
        recently, up_next = checked_items(recently, up_next)
        if not body.strip():
            raise ThreadRefused(Code.BODY_EMPTY)
        title = checked("title", title)
        for field, value in (("summary", summary), ("keywords", keywords), ("body", body)):
            check_encodable(field, value)
        readme = readme_of(docs, thread.root)
        assert readme.content is not None  # `readme_of` refuses a README that isn't text
        check_status(readme.content)
        indexes = KindIndexes(docs, thread.root, "sessions")

        old = None
        if path:
            link = inside(path)
            if not link.startswith(_FOLDER):
                raise ThreadRefused(Code.WRONG_FOLDER, path=path, folder="sessions")
            # Only for the refusal, since a file name may end in a space.
            checked("link", link)
            old = _document(docs, thread.key(link))
            if version is None:
                code = Code.MISSING if old is None else Code.EXISTS
                raise ThreadRefused(code, path=link)
        else:
            slug = slugify(slug)
            if latest := _todays(docs, thread, slug, now):
                raise ThreadRefused(Code.EXISTS, path=latest)
            link = f"{_FOLDER}{now:%Y%m%d-%H%M}-{slug}.md"

        stale = [README] if readme.version != readme_version else []
        if path and (old is None or old.version != version):
            stale.append(link)
        if stale:
            raise ThreadRefused(Code.STALE, files=stale)

        fields = {"title": title, "summary": summary, "keywords": keywords}
        if old is None:
            block, lost = _new_block(fields, now.date()), False
        elif old.content is None:
            # The caller can't have read it, so it isn't replaced.
            raise Refused(StorageCode.BINARY)
        else:
            block, lost = _updated_block(old.content, fields, date_in(link))

        entry = indexes.at(link)
        if entry:
            row = replace(entry.row, title=title)
        else:
            added = (date_in(link) or now.date()).isoformat()
            row = Row(indexes.next_label(), title, link, added=added)
        indexes.put("live", row)

        text = with_status(readme.content, recently, up_next)
        text = with_last_session(text, now.date())

        try:
            written = docs.write(
                thread.key(link),
                f"{block}\n{body.rstrip()}\n",
                old.version if old else None,
            )
        except Refused as refused:
            # The session file isn't held, so another writer may have changed it.
            if refused.code != StorageCode.STALE:
                raise
            raise ThreadRefused(Code.STALE, files=[link]) from None
        indexes.write("live")
        current = readme.version
        if text != readme.content:
            current = docs.write(thread.key(README), text, current).version
    return Saved(Entry("sessions", "live", row), link, written.version, current, lost)
