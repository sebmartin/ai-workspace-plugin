"""Listing the entries of a thread, and finding one by label or by path."""

import shutil

import pytest
from ai_workspace.threads.v3 import list_artifact, resume, star_artifact
from ai_workspace.threads.v3.entries import find_label, find_path, list_entries
from ai_workspace.threads.v3.table import Row
from mddb.local import _Commands


def todo(label: str, state: str, name: str = "") -> Row:
    return Row(label, label, f"./todos/{name or label}.md", state=state)


def artifact(label: str, state: str = "") -> Row:
    return Row(label, label, f"./artifacts/{label}.md", state=state)


def labels(entries) -> list[str]:
    return [entry.row.label for entry in entries]


@pytest.fixture
def filled(thread, seed):
    seed("todos-index.md", todo("T1", "started"), todo("T2", "next"))
    seed("todos-retired.md", todo("T3", "done", "a b"), todo("T4", "dropped"))
    seed("artifacts-index.md", artifact("A1"))
    seed("artifacts-starred.md", artifact("A2"))
    seed("artifacts-retired.md", artifact("A3", "stale"))
    return thread


def test_without_states_the_retired_are_left_out(filled):
    assert labels(list_entries(filled, "artifacts")) == ["A2", "A1"]
    assert labels(list_entries(filled, "todos")) == ["T1", "T2"]
    assert list_entries(filled, "sessions") == []


def test_states_pick_entries_from_every_file(filled):
    assert labels(list_entries(filled, "todos", ["done", "next"])) == ["T2", "T3"]
    assert labels(list_entries(filled, "artifacts", ["stale"])) == ["A3"]


@pytest.mark.parametrize(
    ("kind", "state", "allowed"),
    [
        ("todos", "locked", ("started", "next", "backlog", "parked", "done", "dropped")),
        ("artifacts", "next", ("superseded", "stale")),
        ("sessions", "done", ()),
    ],
)
def test_an_unknown_state(filled, refused, kind, state, allowed):
    with refused("STATE_UNKNOWN") as info:
        list_entries(filled, kind, [state])
    assert info.value.details == {"state": state, "allowed": allowed}


def test_finding_by_label(filled, refused):
    assert find_label(filled, "T4").place == "retired"
    assert find_label(filled, "A2").place == "starred"
    with refused("NO_SUCH_ENTRY"):
        find_label(filled, "T9")


def test_finding_by_path(filled):
    found = find_path(filled, "todos/a b.md")
    assert found is not None and (found.row.label, found.place) == ("T3", "retired")
    assert find_path(filled, "./artifacts/A1.md") == find_label(filled, "A1")
    assert find_path(filled, "todos/none.md") is None
    assert find_path(filled, "attachments/a.pdf") is None


def test_a_damaged_index_of_another_kind_does_not_stop_a_path(filled, put):
    put("sessions-index.md", "stray\n")
    assert find_path(filled, "todos/T1.md") is not None


def test_a_path_outside_the_thread(filled, refused):
    with refused("OUTSIDE_THREAD"):
        find_path(filled, "../a.md")


def test_looking_up_in_a_thread_that_is_gone(thread, folder, refused):
    shutil.rmtree(folder)
    with refused("NO_SUCH_THREAD"):
        list_entries(thread, "todos")
    with refused("NO_SUCH_THREAD"):
        find_label(thread, "T1")
    for path in ("todos/a.md", "memory.md"):
        with refused("NO_SUCH_THREAD"):
            find_path(thread, path)


@pytest.mark.parametrize(
    "look",
    [
        lambda thread: labels(list_entries(thread, "artifacts")),
        lambda thread: [find_label(thread, "A1").row.label],
        lambda thread: [e.row.label for e in [find_path(thread, "artifacts/a.md")] if e],
        lambda thread: ["A1"] if "- A1 [A](./artifacts/a.md)" in resume(thread) else [],
    ],
    ids=["list_entries", "find_label", "find_path", "resume"],
)
def test_an_artifact_starred_while_the_indexes_are_read(thread, put, monkeypatch, look):
    """The star takes the row out of a file that is read after the one it adds it to."""
    list_artifact(thread, put("artifacts/a.md", "x\n"), "A")
    original = _Commands.read
    starred = []

    def starred_between_the_reads(docs, key, *args, **kwargs):
        # The starred file has been read by now, and the live one not yet.
        if key.endswith("artifacts-index.md") and not starred:
            starred.append(True)
            star_artifact(thread, "A1", "when planning")
        return original(docs, key, *args, **kwargs)

    monkeypatch.setattr(_Commands, "read", starred_between_the_reads)
    assert look(thread) == ["A1"]
    assert starred
