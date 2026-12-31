"""Shared setup for the ai_workspace tests."""

import sys
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "lib"))

# The fixtures import inside their bodies, so that the other tests still run if
# the code under test can't be imported.


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """The folder of the workspace, with no threads in it."""
    folder = tmp_path / "workspace"
    for name in ("threads", "archive"):
        (folder / name).mkdir(parents=True)
    return folder


@pytest.fixture
def storage(workspace: Path):
    from mddb import LocalFiles

    return LocalFiles(
        {"workspace": workspace}, links=("threads", "archive"), lock_timeout=10
    )


@pytest.fixture
def thread(storage):
    """A new thread named `t`."""
    from ai_workspace.threads.v3.layout import create
    from ai_workspace.threads.v3.thread import Thread

    made = Thread(storage, "workspace/threads/t")
    template = (REPO / "templates" / "v3" / "thread-template.md").read_text(encoding="utf-8")
    create(made, "t", template, today=date(2026, 1, 1))
    return made


@pytest.fixture
def folder(thread, workspace: Path) -> Path:
    """The folder of `thread`."""
    return workspace / "threads" / "t"


@pytest.fixture
def put(folder: Path):
    """`put(path, text)` writes a file in the thread and returns `./path`."""

    def write(path: str, text: str | bytes) -> str:
        path = path.removeprefix("./")
        file = folder / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode() if isinstance(text, str) else text)
        return f"./{path}"

    return write


@pytest.fixture
def seed(put):
    """`seed(name, *rows)` writes the index file `name` holding those rows."""
    from ai_workspace.threads.v3.table import INDEX_FILES, Table, render

    def write(name: str, *rows) -> None:
        file = next(file for file in INDEX_FILES if file.name == name)
        put(name, render(file, Table(file.columns, rows)))

    return write


def _bytes_under(folder: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.fixture
def refused(workspace: Path):
    """`with refused("STALE"):` asserts that code, and that no file changed."""
    from ai_workspace.threads.v3.refusal import ThreadRefused
    from mddb import Refused

    @contextmanager
    def expect(code: str):
        before = _bytes_under(workspace)
        with pytest.raises((ThreadRefused, Refused)) as info:
            yield info
        assert info.value.code == code
        assert _bytes_under(workspace) == before

    return expect


def _before_each(monkeypatch: pytest.MonkeyPatch, command: str, note) -> None:
    """Call `note(key)` before each call of a storage command, held or not."""
    from mddb.local import _Commands

    original = getattr(_Commands, command)

    def wrapped(docs, key, *args, **kwargs):
        note(key)
        return original(docs, key, *args, **kwargs)

    monkeypatch.setattr(_Commands, command, wrapped)


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The keys changed from here on, in order, relative to the thread `t`."""
    keys: list[str] = []
    for command in ("write", "set_frontmatter", "move", "move_prefix"):
        _before_each(
            monkeypatch,
            command,
            lambda key: keys.append(key.removeprefix("workspace/threads/t/")),
        )
    return keys


@pytest.fixture
def fail_write(monkeypatch: pytest.MonkeyPatch):
    """`fail_write(name, nth)` makes one write to a key ending in `name` fail."""

    def arm(name: str, nth: int = 1) -> None:
        seen = 0

        def note(key: str) -> None:
            nonlocal seen
            if key.endswith(name):
                seen += 1
                if seen == nth:
                    raise OSError(f"the write of {key} was made to fail")

        _before_each(monkeypatch, "write", note)

    return arm
