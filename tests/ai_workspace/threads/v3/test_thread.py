"""A schema 3 thread in storage: creating it, holding it and reading it."""

import shutil
from datetime import date
from pathlib import Path

import mddb.local
import pytest
from ai_workspace.threads.v3.layout import create
from ai_workspace.threads.v3.readme import section
from ai_workspace.threads.v3.refusal import ThreadRefused
from ai_workspace.threads.v3.table import INDEX_FILES, parse
from ai_workspace.threads.v3.thread import (
    Thread,
    exists,
    inside,
    readme_of,
    text_of,
)
from mddb import Refused

ROOT = "workspace/threads/t"
TEMPLATE = (
    Path(__file__).resolve().parents[4] / "templates" / "v3" / "thread-template.md"
).read_text(encoding="utf-8")


def test_a_new_thread_has_its_marker_indexes_and_readme(thread, folder):
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["schema-version", "README.md", *(f.name for f in INDEX_FILES)]
    )
    assert (folder / "schema-version").read_text() == "3\n"
    for file in INDEX_FILES:
        assert parse(file, (folder / file.name).read_text()).rows == ()
    text = (folder / "README.md").read_text(encoding="utf-8")
    assert text.startswith("# Thread: t\n\n**Started**: 2026-01-01\n")
    assert "**Last Session**: 2026-01-01\n" in text
    assert section(text, "Todos") == "**Started**\n- None\n\n**Next**\n- None"
    assert text.endswith(
        "---\n\n**Indexes**: [sessions](./sessions-index.md) · [decisions](./decisions-index.md) "
        "([retired](./decisions-retired.md)) · [artifacts](./artifacts-index.md) "
        "([starred](./artifacts-starred.md), [retired](./artifacts-retired.md)) · "
        "[todos](./todos-index.md) ([retired](./todos-retired.md))\n"
    )


def test_an_about_goes_in_the_readme_as_given(storage, workspace):
    create(Thread(storage, ROOT), "t", TEMPLATE, about=r"  Paths like C:\new and \1.  ")
    text = (workspace / "threads/t/README.md").read_text(encoding="utf-8")
    assert section(text, "About") == r"Paths like C:\new and \1."


def test_a_bad_about_creates_nothing(storage, workspace, refused):
    with refused("ABOUT_TOO_LONG"):
        create(Thread(storage, ROOT), "t", TEMPLATE, about="word " * 51)
    assert not (workspace / "threads/t").exists()


def test_the_readme_is_written_last(writes, storage):
    create(Thread(storage, ROOT), "t", TEMPLATE)
    assert writes == ["schema-version", *(f.name for f in INDEX_FILES), "README.md"]


def test_a_thread_is_not_created_twice(thread, refused):
    with refused("EXISTS"):
        create(thread, "t", TEMPLATE, today=date(2026, 2, 2))


@pytest.mark.parametrize("names", [("README.md", "sessions-index.md"), ("memory.md",)])
def test_a_folder_in_use_is_left_as_it_is(storage, workspace, refused, names):
    # A schema 1 thread has no marker, so writing one would change its schema.
    old = workspace / "threads/t"
    old.mkdir()
    for name in names:
        (old / name).write_text("# Old\n")
    with refused("EXISTS"):
        create(Thread(storage, ROOT), "t", TEMPLATE)


def test_a_create_that_stops_partway_is_not_yet_a_thread(
    storage, workspace, fail_write, refused
):
    made = Thread(storage, ROOT)
    fail_write("todos-index.md")
    with pytest.raises(OSError):
        create(made, "t", TEMPLATE)
    assert not (workspace / "threads/t/README.md").exists()
    with refused("NO_SUCH_THREAD"), made.changing("README.md"):
        pass


def test_holding_a_thread_that_is_gone(thread, folder, refused):
    shutil.rmtree(folder)
    with refused("NO_SUCH_THREAD") as info, thread.changing("README.md"):
        pass
    assert info.value.details == {"thread": "t"}


def test_holding_a_thread_that_is_moved_while_waiting(thread, monkeypatch):
    open_document = mddb.local._open_document

    def open_then_archive(path, mode):
        # A caller waits for a lock with the file open, so the move comes after.
        file = open_document(path, mode)
        thread.storage.move_prefix(ROOT, "workspace/archive/t")
        return file

    monkeypatch.setattr(mddb.local, "_open_document", open_then_archive)
    with pytest.raises(ThreadRefused) as info, thread.changing("README.md"):
        pass
    assert info.value.code == "NO_SUCH_THREAD"
    assert info.value.details == {"thread": "t"}
    # Storage said the file was stale, and not that it wasn't found.
    assert isinstance(info.value.__context__, Refused)
    assert info.value.__context__.code == "STALE"


def test_a_missing_index_is_never_an_empty_one(thread, folder, refused):
    (folder / "todos-index.md").unlink()
    with (
        refused("INDEX_UNREADABLE") as info,
        thread.changing("todos-index.md", "README.md"),
    ):
        pass
    assert info.value.details == {"file": "todos-index.md", "lines": []}


def test_a_missing_file_that_is_not_an_index_keeps_the_storage_refusal(thread, refused):
    with refused("NOT_FOUND"), thread.changing("README.md", "memory.md"):
        pass


def test_a_refusal_inside_the_block_is_passed_on(thread, refused):
    with refused("NOT_FOUND"), thread.changing("README.md") as docs:
        docs.read(thread.key("memory.md"))


def test_a_key_is_under_the_thread(thread):
    assert thread.key("./a.md") == thread.key("a.md") == f"{ROOT}/a.md"


@pytest.mark.parametrize("path", ["../x.md", "/x.md", "a/../../x", ".", ""])
def test_a_path_outside_the_thread(path):
    with pytest.raises(ThreadRefused) as info:
        inside(path)
    assert info.value.code == "OUTSIDE_THREAD"
    assert info.value.details == {"path": path}


@pytest.mark.parametrize(
    ("path", "written"),
    [
        ("todos//a.md", "./todos/a.md"),
        ("./todos/a.md", "./todos/a.md"),
        ("artifacts/site/", "./artifacts/site"),
        ("todos/x/../a.md", "./todos/a.md"),
    ],
)
def test_a_path_inside_the_thread_has_one_spelling(path, written):
    assert inside(path) == written


def test_what_exists(thread, folder, put):
    put("artifacts/a.md", "a")
    put("artifacts/site/index.html", "<p>")
    put("artifacts/image.png", b"\0\1")
    (folder / "artifacts" / "empty").mkdir()
    for there in ("artifacts/a.md", "artifacts/site", "artifacts/image.png"):
        assert exists(thread.storage, thread.key(there)), there
    for gone in ("artifacts/b.md", "artifacts/empty"):
        assert not exists(thread.storage, thread.key(gone)), gone


def test_the_text_of_a_document(thread, put):
    put("a.md", "one\r\ntwo\r\n")
    put("image.png", b"\0\1")
    assert text_of(thread.storage, thread.key("a.md")) == "one\ntwo\n"
    assert text_of(thread.storage, thread.key("image.png")) is None
    assert text_of(thread.storage, thread.key("b.md")) is None


def test_the_readme_of_a_thread(thread):
    readme = readme_of(thread.storage, thread.root)
    assert readme.content is not None and readme.content.startswith("# Thread: t\n")


def test_a_thread_without_a_readme(thread, folder, refused):
    (folder / "README.md").unlink()
    with refused("NO_SUCH_THREAD") as info:
        readme_of(thread.storage, thread.root)
    assert info.value.details == {"thread": "t"}


def test_a_readme_that_is_not_text(thread, put, refused):
    put("README.md", b"\0\1")
    with refused("README_UNREADABLE"):
        readme_of(thread.storage, thread.root)
