"""All the index files of one kind, read and changed together.

Every change to a kind holds its live index and reads all its files. That keeps
labels unique, and lets a change that stopped partway be repeated.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from mddb import Code as StorageCode
from mddb import Documents, Refused

from ai_workspace.threads.v3.readme import check_todos, with_todos
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import (
    PREFIXES,
    IndexFile,
    Kind,
    Place,
    Row,
    Table,
    files_of,
    lost_column,
    parse,
    render,
)
from ai_workspace.threads.v3.thread import (
    README,
    Thread,
    check_still_there,
    readme_of,
)
from ai_workspace.threads.v3.tiers import grouped


@dataclass(frozen=True)
class Entry:
    """One row and the file it is in."""

    kind: Kind
    place: Place
    row: Row


@dataclass(frozen=True, kw_only=True)
class Changed:
    """What a change did."""

    entries: tuple[Entry, ...] = ()  # as they are after the change
    file_unchanged: tuple[str, ...] = ()  # links of entry files that were left alone
    title_problem: str = ""  # a code
    next: int = 0
    next_empty: bool = False
    star_dropped: str = ""


def kind_of(label: str) -> Kind:
    """The kind of entry that a label names."""
    for kind, prefix in PREFIXES.items():
        if re.fullmatch(f"{prefix}[1-9][0-9]*", label):
            return kind
    raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)


@dataclass
class _Index:
    """One index file as it was last read or written, and its rows in memory."""

    file: IndexFile
    columns: tuple[str, ...]
    rows: list[Row]
    text: str
    version: str


class KindIndexes:
    """The index files of one kind.

    `put`, `drop` and `set_rows` change the rows in memory only, so that an
    operation can make every change that may be refused before it writes.
    """

    def __init__(self, docs: Documents, root: str, kind: Kind):
        self.kind: Kind = kind
        self._docs = docs
        self._root = root
        self._indexes: dict[Place, _Index] = self._read_all()

    def _key(self, name: str) -> str:
        return f"{self._root}/{name}"

    def _read(self, file: IndexFile) -> _Index:
        key = self._key(file.name)
        try:
            document = self._docs.read(key)
        except Refused as refused:
            if refused.code == StorageCode.NOT_FOUND:
                check_still_there(self._docs, [key])
            raise
        table = parse(file, document.content)
        assert document.content is not None  # `parse` refuses a file that isn't text
        rows = list(table.rows)
        if self.kind == "todos" and file.place == "live":
            rows = grouped(rows)
        return _Index(file, table.columns, rows, document.content, document.version)

    def _read_all(self) -> dict[Place, _Index]:
        """The files of the kind as they all were at one moment.

        A caller that holds nothing could otherwise read one file before a change
        and the next after it, and miss a row that was moving between them. So
        the files are read until a second reading finds them as the first did.
        A change adds a row to one file before it takes it out of the other, so
        what is there at any one moment has every entry.
        """
        files = files_of(self.kind)
        found = [self._read(file) for file in files]
        # One file is always read whole.
        while len(files) > 1:
            again = [self._read(file) for file in files]
            if [index.version for index in again] == [index.version for index in found]:
                break
            found = again
        # In the order that decides which row counts.
        return {index.file.place: index for index in found}

    def rows(self, place: Place) -> list[Row]:
        return list(self._indexes[place].rows)

    def _all(self) -> Iterator[Entry]:
        """Every row of every file, the ones that count first."""
        for place, index in self._indexes.items():
            for row in index.rows:
                yield Entry(self.kind, place, row)

    def entries(self) -> list[Entry]:
        """One entry for each label."""
        found: dict[str, Entry] = {}
        for entry in self._all():
            found.setdefault(entry.row.label, entry)
        return list(found.values())

    def find(self, label: str) -> Entry:
        for entry in self._all():
            if entry.row.label == label:
                return entry
        raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)

    def at(self, link: str, *, copy_of: Row | None = None) -> Entry | None:
        """The entry with a row for `link`, in any of the files.

        Rows with the label and title of `copy_of` are copies of that entry, and
        are passed over.
        """
        own = (copy_of.label, copy_of.title) if copy_of else None
        return next(
            (
                entry
                for entry in self._all()
                if entry.row.link == link and (entry.row.label, entry.row.title) != own
            ),
            None,
        )

    def next_label(self) -> str:
        highest = max((int(entry.row.label[1:]) for entry in self._all()), default=0)
        return f"{PREFIXES[self.kind]}{highest + 1}"

    def set_rows(self, place: Place, rows: list[Row]) -> None:
        self._indexes[place].rows = list(rows)

    def put(self, place: Place, row: Row, at: int | None = None) -> None:
        """Add a row, at the bottom unless `at` says where.

        A row with the same label and link is replaced where it is, which is what
        lets a change that stopped partway be repeated. A row from another file
        may have cells in unknown columns, and those columns are added to this
        one so that the cells aren't lost. A row with a cell this file has no
        room for is refused.
        """
        index = self._indexes[place]
        if column := lost_column(index.file, row):
            reason = f"{index.file.name} uses the column of that name for something else"
            raise ThreadRefused(Code.UNREPRESENTABLE, field=column, reason=reason)
        rows = index.rows
        found = next((i for i, there in enumerate(rows) if there.label == row.label), None)
        if found is None:
            rows.insert(len(rows) if at is None else at, row)
        elif rows[found].link == row.link:
            rows[found] = row
        else:
            raise ThreadRefused(
                Code.LABEL_CONFLICT, label=row.label, links=(rows[found].link, row.link)
            )
        index.columns += tuple(
            name for name, cell in row.extra.items() if cell and name not in index.columns
        )

    def drop(self, label: str, *places: Place) -> None:
        for place in places:
            self.set_rows(place, [row for row in self.rows(place) if row.label != label])

    def write(self, *places: Place) -> None:
        """Write these files in this order, leaving out any that wouldn't change."""
        for place in places:
            index = self._indexes[place]
            text = render(index.file, Table(index.columns, tuple(index.rows)))
            if text != index.text:
                written = self._docs.write(self._key(index.file.name), text, index.version)
                index.text, index.version = text, written.version

    def check_readme(self) -> None:
        """Refuse a README that `write_readme` couldn't rewrite."""
        if self.kind == "todos":
            content = readme_of(self._docs, self._root).content
            assert content is not None  # `readme_of` refuses a README that isn't text
            check_todos(content)

    def readme_drops(self, label: str) -> bool:
        """Whether rewriting the README would take out a line for this label."""
        if self.kind != "todos":
            return False
        content = readme_of(self._docs, self._root).content
        assert content is not None  # `readme_of` refuses a README that isn't text
        line = f"\n- {label} ["
        return content.count(line) > with_todos(content, self.rows("live")).count(line)

    def write_readme(self) -> None:
        """Rewrite the Todos section. Other kinds have no part of the README."""
        if self.kind != "todos":
            return
        readme = readme_of(self._docs, self._root)
        assert readme.content is not None  # `readme_of` refuses a README that isn't text
        text = with_todos(readme.content, self.rows("live"))
        if text != readme.content:
            self._docs.write(self._key(README), text, readme.version)


@contextmanager
def changing_kind(thread: Thread, kind: Kind) -> Iterator[tuple[Documents, KindIndexes]]:
    """Hold what a change to one kind needs, and read it.

    The live index is held even when only another file of the kind changes, and
    the README too for todos. A thread without a README is refused.
    """
    names = [file.name for file in files_of(kind) if file.place == "live"]
    if kind == "todos":
        names.append(README)
    with thread.changing(*names) as docs:
        # Holding the indexes works without a README, so it is looked for here.
        check_still_there(docs, [thread.key(README)])
        indexes = KindIndexes(docs, thread.root, kind)
        indexes.check_readme()
        yield docs, indexes
