"""Creating, listing, archiving and restoring threads."""

import os
import shutil
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path

import pytest
from ai_workspace.catalog import (
    SCHEMA,
    WORKSPACE,
    archive_thread,
    create_thread,
    list_threads,
    restore_thread,
    schema_of,
    thread_at,
)
from ai_workspace.threads.v3 import ThreadRefused, add_todo, resume
from ai_workspace.threads.v3.table import INDEX_FILES
from mddb import Refused

LIVE_INDEXES = [file.name for file in INDEX_FILES if file.place == "live"]


def _files_under(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def _lay_out(folder: Path, marker: str | bytes | None) -> None:
    """A thread folder made by hand, as another schema would leave it."""
    (folder / "todos").mkdir(parents=True)
    (folder / "README.md").write_bytes(b"# Thread\r\n\r\nAn older one.\r\n")
    (folder / "todos" / "one.md").write_bytes(b"\xef\xbb\xbfone\n")
    (folder / "picture.png").write_bytes(b"\x00\xff")
    if marker is not None:
        data = marker.encode() if isinstance(marker, str) else marker
        (folder / "schema-version").write_bytes(data)


def _waits(call: Future) -> None:
    """Assert that the call is still waiting, which here means for a lock."""
    assert not wait([call], timeout=0.3).done


def test_a_created_thread_can_be_resumed(storage, workspace):
    made = create_thread(storage, "my-thread", "A thread about tests.")

    assert made == thread_at(storage, "my-thread")
    assert made.root == f"{WORKSPACE}/threads/my-thread"
    assert schema_of(storage, "my-thread") == SCHEMA == 3
    assert "A thread about tests." in resume(made)


@pytest.mark.parametrize(
    ("taken", "where"),
    [
        ("threads/taken/README.md", "live"),
        ("threads/taken/", "live"),
        ("archive/taken/README.md", "archived"),
        ("archive/taken/", "archived"),
        ("archive/2024-taken.tar.gz", "archived"),
        ("archive/taken.tar.gz", "archived"),
    ],
)
def test_a_taken_name_is_refused(storage, workspace, refused, taken, where):
    path = workspace / taken
    if taken.endswith("/"):
        path.mkdir()
    else:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")

    with refused("EXISTS") as info:
        create_thread(storage, "taken")

    assert info.value.details == {"thread": "taken", "where": where}


def test_a_new_name_has_to_be_kebab_case(storage, refused):
    with refused("THREAD_NAME_INVALID") as info:
        create_thread(storage, "Bad_Name")

    assert info.value.details == {"thread": "Bad_Name"}


def test_an_about_that_is_refused_creates_nothing(storage, workspace, refused):
    with refused("ABOUT_TOO_LONG"):
        create_thread(storage, "wordy", "word " * 51)

    assert not (workspace / "threads" / "wordy").exists()


def test_threads_are_listed_newest_first(storage, workspace):
    for name, modified in (("older", 1_000), ("newest", 3_000), ("middle", 2_000)):
        create_thread(storage, name)
        os.utime(workspace / "threads" / name / "README.md", (modified, modified))
    (workspace / "threads" / "no-readme").mkdir()
    (workspace / "threads" / "no-readme" / "notes.md").write_bytes(b"x")
    (workspace / "threads" / "older" / "artifacts").mkdir()
    (workspace / "threads" / "older" / "artifacts" / "README.md").write_bytes(b"x")

    assert list_threads(storage) == ["newest", "middle", "older"]


def test_a_workspace_without_a_threads_folder_has_no_threads(storage, workspace):
    shutil.rmtree(workspace / "threads")

    assert list_threads(storage) == []


@pytest.mark.parametrize(
    ("marker", "schema"),
    [(None, 1), ("2\n", 2), ("4", 4), ("three\n", None), (b"\x00\x01", None)],
)
def test_the_schema_of_a_thread_comes_from_its_marker(storage, workspace, marker, schema):
    _lay_out(workspace / "threads" / "old", marker)

    assert schema_of(storage, "old") == schema


@pytest.mark.parametrize(
    ("name", "marker"),
    [("two", "2\n"), ("one", None), ("Q3 planning", None), ("odd", "three\n")],
)
def test_a_thread_of_another_schema_moves_whole(storage, workspace, name, marker):
    live = workspace / "threads" / name
    archived = workspace / "archive" / name
    _lay_out(live, marker)
    before = _files_under(live)

    archive_thread(storage, name)
    assert not live.exists()
    assert _files_under(archived) == before

    restore_thread(storage, name)
    assert not archived.exists()
    assert _files_under(live) == before


def test_a_schema_3_thread_moves_whole(storage, thread, workspace):
    add_todo(thread, "x", text="x")
    live = workspace / "threads" / "t"
    archived = workspace / "archive" / "t"
    before = _files_under(live)

    archive_thread(storage, "t")
    assert not live.exists()
    assert _files_under(archived) == before
    assert list_threads(storage) == []

    restore_thread(storage, "t")
    assert not archived.exists()
    assert _files_under(live) == before


@pytest.mark.parametrize("operation", [archive_thread, restore_thread])
@pytest.mark.parametrize("name", ["../x", "a/b", "..", ""])
def test_a_name_that_is_not_one_folder_is_refused(storage, refused, operation, name):
    with refused("THREAD_NAME_INVALID") as info:
        operation(storage, name)

    assert info.value.details == {"thread": name}


@pytest.mark.parametrize("live", [True, False])
def test_a_name_the_archive_has_is_not_archived_over(storage, workspace, refused, live):
    if live:
        create_thread(storage, "twice")
    (workspace / "archive" / "twice").mkdir()

    with refused("EXISTS") as info:
        archive_thread(storage, "twice")

    assert info.value.details == {"thread": "twice", "where": "archived"}


def test_a_tarball_does_not_stop_a_thread_being_archived(storage, workspace):
    _lay_out(workspace / "threads" / "back", None)
    (workspace / "archive" / "2024-back.tar.gz").write_bytes(b"x")

    archive_thread(storage, "back")

    assert (workspace / "archive" / "back" / "README.md").exists()


def test_an_unknown_name_is_not_archived_or_restored(storage, refused):
    for operation in (archive_thread, restore_thread):
        with refused("NO_SUCH_THREAD") as info:
            operation(storage, "nothing")
        assert info.value.details == {"thread": "nothing"}


def test_a_thread_is_not_restored_onto_a_live_one(storage, workspace, refused):
    create_thread(storage, "twice")
    _lay_out(workspace / "archive" / "twice", None)

    with refused("EXISTS") as info:
        restore_thread(storage, "twice")

    assert info.value.details == {"thread": "twice", "where": "live"}


def test_a_tarball_is_left_to_be_unpacked(storage, workspace, refused):
    (workspace / "archive" / "2024-packed.tar.gz").write_bytes(b"x")

    with refused("LEGACY_ARCHIVE") as info:
        restore_thread(storage, "packed")

    assert info.value.details == {"tarball": "2024-packed.tar.gz"}


def test_a_thread_restored_by_someone_else_is_gone(storage, workspace, monkeypatch):
    from mddb.local import _Commands

    _lay_out(workspace / "archive" / "gone", None)
    move_prefix = _Commands.move_prefix

    def after_the_other_one(docs, prefix, to):
        shutil.rmtree(workspace / "archive" / "gone")
        move_prefix(docs, prefix, to)

    monkeypatch.setattr(_Commands, "move_prefix", after_the_other_one)

    with pytest.raises(ThreadRefused) as info:
        restore_thread(storage, "gone")

    assert info.value.code == "NO_SUCH_THREAD"


def test_a_refusal_from_storage_keeps_its_code(storage, workspace, refused):
    create_thread(storage, "blocked")
    os.symlink(workspace / "nowhere", workspace / "archive" / "blocked")

    with refused("EXISTS") as info:
        archive_thread(storage, "blocked")

    assert isinstance(info.value, Refused)


@pytest.mark.parametrize("index", LIVE_INDEXES)
def test_a_change_in_progress_is_archived_with_the_thread(storage, thread, workspace, index):
    with ThreadPoolExecutor() as pool:
        with thread.changing(index) as docs:
            archiving = pool.submit(archive_thread, storage, "t")
            _waits(archiving)
            docs.write(thread.key("decisions/a.md"), "a")
        archiving.result(timeout=10)

    assert (workspace / "archive" / "t" / "decisions" / "a.md").exists()
    assert not (workspace / "threads" / "t").exists()


def test_a_change_after_an_archive_is_refused(storage, thread, workspace, refused):
    archive_thread(storage, "t")

    with refused("NO_SUCH_THREAD"):
        add_todo(thread, "x", text="x")

    assert not (workspace / "threads" / "t").exists()


def test_a_change_that_waited_for_an_archive_is_refused(thread, workspace):
    with ThreadPoolExecutor() as pool:
        with thread.changing(*LIVE_INDEXES, "README.md") as docs:
            adding = pool.submit(add_todo, thread, "x", text="x")
            _waits(adding)
            docs.move_prefix(thread.root, f"{WORKSPACE}/archive/t")
        with pytest.raises(ThreadRefused) as info:
            adding.result(timeout=10)

    assert info.value.code == "NO_SUCH_THREAD"
    assert not (workspace / "threads" / "t").exists()
    assert not (workspace / "archive" / "t" / "todos").exists()


@pytest.mark.parametrize("marker", ["<<<<<<< ours\n3\n", "2\n", None])
def test_a_damaged_marker_does_not_let_a_change_be_overtaken(storage, thread, workspace, marker):
    # Changes don't read the marker, so what archiving holds can't depend on it.
    path = workspace / "threads" / "t" / "schema-version"
    if marker is None:
        path.unlink()
    else:
        path.write_text(marker)

    with ThreadPoolExecutor() as pool:
        with thread.changing("decisions-index.md") as docs:
            archiving = pool.submit(archive_thread, storage, "t")
            _waits(archiving)
            docs.write(thread.key("decisions/a.md"), "a")
        archiving.result(timeout=10)

    assert (workspace / "archive" / "t" / "decisions" / "a.md").exists()
    assert not (workspace / "threads" / "t").exists()


@pytest.mark.parametrize("missing", LIVE_INDEXES)
def test_a_thread_missing_an_index_can_still_be_archived(storage, thread, workspace, missing):
    live = workspace / "threads" / "t"
    (live / missing).unlink()
    before = _files_under(live)
    other = next(name for name in LIVE_INDEXES if name != missing)

    with ThreadPoolExecutor() as pool:
        with thread.changing(other):
            archiving = pool.submit(archive_thread, storage, "t")
            _waits(archiving)
        archiving.result(timeout=10)

    assert not live.exists()
    assert _files_under(workspace / "archive" / "t") == before
