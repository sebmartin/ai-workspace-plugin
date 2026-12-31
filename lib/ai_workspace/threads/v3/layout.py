"""Laying out a new thread."""

from datetime import date

from mddb import Code as StorageCode
from mddb import Refused

from ai_workspace.threads.v3.readme import checked_about, with_about
from ai_workspace.threads.v3.table import INDEX_FILES, empty
from ai_workspace.threads.v3.thread import MARKER, README, Thread, exists


def create(
    thread: Thread,
    name: str,
    template: str,
    about: str = "",
    today: date | None = None,
) -> None:
    """Write a new thread's marker, its empty index files and its README.

    `template` is the text of the README template. A folder that already has a
    document in it is refused as `EXISTS`.
    """
    if about:
        about = checked_about(about)
    readme = template.replace("[YYYY-MM-DD]", (today or date.today()).isoformat())
    readme = readme.replace("[Thread Name]", name)
    if about:
        readme = with_about(readme, about)

    # Without this, a folder with no marker, which is a schema 1 thread, would be
    # marked and given index files before one of the writes was refused.
    if exists(thread.storage, thread.root):
        raise Refused(StorageCode.EXISTS)

    thread.storage.write(thread.key(MARKER), "3\n")
    # Every index is made now, because storage can only lock a file that exists.
    for file in INDEX_FILES:
        thread.storage.write(thread.key(file.name), empty(file))
    # The README is last, so a thread that has one has all its indexes.
    thread.storage.write(thread.key(README), readme)
