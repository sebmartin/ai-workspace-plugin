"""Listing the entries of a thread, and finding one by label or by path."""

import shutil

import pytest
from ai_workspace.threads.v3.entries import find_label, find_path, list_entries
from ai_workspace.threads.v3.table import Row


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
