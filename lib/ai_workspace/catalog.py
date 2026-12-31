"""The threads of a workspace: creating, listing, archiving and restoring them.

This is for schema 3, and no tool uses it yet. Everything goes through storage.
"""

from mddb import Code as StorageCode
from mddb import Documents, Refused, Storage

from ai_workspace.plugin import get_template_path
from ai_workspace.threads import validate_thread_name
from ai_workspace.threads.v3.layout import create
from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import INDEX_FILES
from ai_workspace.threads.v3.thread import MARKER, README, Thread, exists
from ai_workspace.workspace import names_one_directory

WORKSPACE = "workspace"
SCHEMA = 3

_THREADS = f"{WORKSPACE}/threads"
_ARCHIVE = f"{WORKSPACE}/archive"
_TARBALL = ".tar.gz"


def thread_at(storage: Storage, name: str) -> Thread:
    """The live thread of this name, whether or not there is one.

    A name that isn't a single folder is refused as `THREAD_NAME_INVALID`. Names
    from before the kebab-case rule are accepted.
    """
    if not names_one_directory(name):
        raise ThreadRefused(Code.THREAD_NAME_INVALID, thread=name)
    return Thread(storage, f"{_THREADS}/{name}")


def schema_of(docs: Documents, name: str) -> int | None:
    """The schema of a live thread, or None if its marker can't be read.

    A thread without a marker is schema 1.
    """
    try:
        text = docs.read(f"{_THREADS}/{name}/{MARKER}").content
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return 1
    except OSError:
        return None
    if text is None:
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


def create_thread(storage: Storage, name: str, about: str = "") -> Thread:
    """Make a new thread. Its name has to be kebab-case and not taken."""
    if not validate_thread_name(name):
        raise ThreadRefused(Code.THREAD_NAME_INVALID, thread=name)
    thread = thread_at(storage, name)
    if _there(storage, thread.root):
        raise ThreadRefused(Code.EXISTS, thread=name, where="live")
    if _there(storage, f"{_ARCHIVE}/{name}") or _tarball_of(storage, name):
        raise ThreadRefused(Code.EXISTS, thread=name, where="archived")
    template = get_template_path("v3/thread-template.md").read_text(encoding="utf-8")
    create(thread, name, template, about)
    return thread


def list_threads(storage: Storage) -> list[str]:
    """The names of the live threads, the one whose README changed last first.

    A folder without a README is left out.
    """
    try:
        readmes = storage.glob(f"*/{README}", _THREADS)
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return []
    readmes.sort(key=lambda found: found.modified or 0, reverse=True)
    return [found.key.split("/")[-2] for found in readmes]


def archive_thread(storage: Storage, name: str) -> None:
    """Move a live thread, of any schema, into the archive.

    Every change to a thread holds its README or a live index, so holding them
    lets a change in progress finish and refuses one that comes later.
    """
    thread = thread_at(storage, name)
    target = f"{_ARCHIVE}/{name}"
    # A tarball of the name doesn't count, because a thread restored from one
    # leaves it behind. `move_prefix` refuses a target that appears after this.
    if _there(storage, target):
        raise ThreadRefused(Code.EXISTS, thread=name, where="archived")

    # The marker isn't asked, because a change doesn't read it, and a schema 3
    # thread with a damaged marker still takes changes. An index that is missing
    # can't be held, and no change that needs it can be in progress.
    indexes = [
        file.name
        for file in INDEX_FILES
        if file.place == "live" and exists(storage, thread.key(file.name))
    ]
    with thread.changing(README, *indexes) as docs:
        docs.move_prefix(thread.root, target)


def restore_thread(storage: Storage, name: str) -> None:
    """Move an archived thread back. Nothing changes an archived thread."""
    thread = thread_at(storage, name)
    source = f"{_ARCHIVE}/{name}"
    if _there(storage, thread.root):
        raise ThreadRefused(Code.EXISTS, thread=name, where="live")
    if not _there(storage, source):
        tarball = _tarball_of(storage, name)
        if tarball:
            raise ThreadRefused(Code.LEGACY_ARCHIVE, tarball=tarball)
        raise ThreadRefused(Code.NO_SUCH_THREAD, thread=name)
    try:
        storage.move_prefix(source, thread.root)
    except Refused as refused:
        # Someone else can restore the thread after the check above.
        if refused.code != StorageCode.NOT_FOUND or _there(storage, source):
            raise
        raise ThreadRefused(Code.NO_SUCH_THREAD, thread=name) from None


def _there(docs: Documents, key: str) -> bool:
    """Whether a folder or document is at the key. An empty folder counts."""
    try:
        docs.glob("**", key)
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return False
    return True


def _tarball_of(docs: Documents, name: str) -> str | None:
    """The file name of the archive from before 3.0 that holds this thread.

    Those are named `<year>-<thread>.tar.gz`, or without the year.
    """
    try:
        found = docs.glob(f"*{_TARBALL}", _ARCHIVE)
    except Refused as refused:
        if refused.code != StorageCode.NOT_FOUND:
            raise
        return None
    for file in found:
        tarball = file.key.rsplit("/", 1)[-1]
        stem = tarball.removesuffix(_TARBALL)
        head, sep, rest = stem.partition("-")
        if (rest if sep and head.isdigit() else stem) == name:
            return tarball
    return None
