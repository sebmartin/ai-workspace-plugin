"""All the index files of one kind, read and changed together."""

import shutil

import pytest
from ai_workspace.threads.v3.indexes import Entry, KindIndexes, changing_kind, kind_of
from ai_workspace.threads.v3.table import Row


def todo(label: str, state: str = "backlog", name: str = "") -> Row:
    name = name or label.lower()
    return Row(label, name, f"./todos/{name}.md", state=state, added="2026-12-01")


def decision(label: str, state: str = "locked") -> Row:
    return Row(label, label, f"./decisions/{label}.md", state=state, added="2026-12-01")


def artifact(label: str, name: str = "", state: str = "") -> Row:
    name = name or label.lower()
    return Row(label, name, f"./artifacts/{name}.md", state=state, added="2026-12-01")


@pytest.fixture
def of(thread):
    """`of(kind)` reads the indexes of that kind, without a hold."""
    return lambda kind: KindIndexes(thread.storage, thread.root, kind)


@pytest.mark.parametrize(
    ("label", "kind"),
    [("T1", "todos"), ("D20", "decisions"), ("A3", "artifacts"), ("S4", "sessions")],
)
def test_the_kind_of_a_label(label, kind):
    assert kind_of(label) == kind


@pytest.mark.parametrize("label", ["", "T", "T0", "T01", "X1", "t1", "T1 "])
def test_what_is_not_a_label(label, refused):
    with refused("NO_SUCH_ENTRY") as info:
        kind_of(label)
    assert info.value.details == {"label": label}


def test_an_empty_thread_starts_its_labels_at_one(of):
    assert of("todos").next_label() == "T1"
    assert of("decisions").next_label() == "D1"


def test_the_next_label_is_past_every_file(of, seed):
    seed("todos-index.md", todo("T3"))
    seed("todos-retired.md", todo("T9", "done"))
    assert of("todos").next_label() == "T10"


def test_a_row_with_the_same_link_is_replaced_in_place(of, seed):
    seed("todos-index.md", todo("T1"), todo("T2"))
    indexes = of("todos")
    again = Row("T1", "Renamed", "./todos/t1.md", state="backlog")
    indexes.put("live", again, at=2)
    assert indexes.rows("live") == [again, todo("T2")]


def test_a_label_with_two_links_is_a_conflict(of, seed, refused):
    seed("todos-index.md", todo("T1"))
    indexes = of("todos")
    with refused("LABEL_CONFLICT") as info:
        indexes.put("live", todo("T1", name="other"))
    assert info.value.details == {
        "label": "T1",
        "links": ("./todos/t1.md", "./todos/other.md"),
    }
    assert indexes.rows("live") == [todo("T1")]


def test_a_new_row_goes_to_the_bottom_unless_told_where(of, seed):
    seed("todos-index.md", todo("T1"), todo("T2"))
    indexes = of("todos")
    indexes.put("live", todo("T3"))
    indexes.put("live", todo("T4"), at=1)
    assert [row.label for row in indexes.rows("live")] == ["T1", "T4", "T2", "T3"]


def test_rows_are_changed_in_memory_only(of, seed, writes):
    seed("todos-index.md", todo("T1"), todo("T2"))
    indexes = of("todos")
    indexes.put("retired", todo("T1", "done"))
    indexes.drop("T1", "live", "retired")
    assert indexes.rows("live") == [todo("T2")]
    assert indexes.rows("retired") == []
    indexes.set_rows("live", [todo("T5")])
    assert indexes.rows("live") == [todo("T5")]
    indexes.rows("live").clear()
    assert indexes.rows("live") == [todo("T5")]
    assert writes == []


def test_one_entry_per_label_and_the_starred_row_counts(of, seed):
    seed("artifacts-starred.md", artifact("A1", "starred"))
    seed("artifacts-index.md", artifact("A1", "live"), artifact("A2"))
    seed("artifacts-retired.md", artifact("A1", "old", "stale"), artifact("A3", state="stale"))
    indexes = of("artifacts")
    starred = Entry("artifacts", "starred", artifact("A1", "starred"))
    assert indexes.entries() == [
        starred,
        Entry("artifacts", "live", artifact("A2")),
        Entry("artifacts", "retired", artifact("A3", state="stale")),
    ]
    assert indexes.find("A1") == starred


def test_the_live_row_counts_over_the_retired_one(of, seed):
    seed("artifacts-index.md", artifact("A1", "live"))
    seed("artifacts-retired.md", artifact("A1", "old", "stale"))
    indexes = of("artifacts")
    live = Entry("artifacts", "live", artifact("A1", "live"))
    assert indexes.entries() == [live]
    assert indexes.find("A1") == live


def test_a_label_no_file_holds(of, refused):
    with refused("NO_SUCH_ENTRY") as info:
        of("todos").find("T7")
    assert info.value.details == {"label": "T7"}


def test_the_entry_at_a_link(of, seed):
    seed("todos-index.md", todo("T1"))
    seed("todos-retired.md", todo("T1", "done"), todo("T2", "done"))
    indexes = of("todos")
    assert indexes.at("./todos/t1.md") == Entry("todos", "live", todo("T1"))
    assert indexes.at("./todos/t2.md") == Entry("todos", "retired", todo("T2", "done"))
    assert indexes.at("./todos/none.md") is None


def test_todos_are_read_grouped_by_tier(of, seed):
    seed(
        "todos-index.md",
        todo("T1", "parked"),
        todo("T2", "next"),
        todo("T3", "started"),
        todo("T4", "next"),
    )
    assert [row.label for row in of("todos").rows("live")] == ["T3", "T2", "T4", "T1"]


def test_only_the_named_files_are_written(thread, folder, seed, writes):
    # A hand-aligned table reads the same and would be written back differently.
    aligned = (
        "| #  | State   | Todo                 | Added      |\n"
        "|----|---------|----------------------|------------|\n"
        "| T1 | backlog | [t1](./todos/t1.md)  | 2026-12-01 |\n"
    )
    (folder / "todos-index.md").write_text(aligned)
    with changing_kind(thread, "todos") as (_, indexes):
        indexes.put("retired", todo("T2", "done"))
        indexes.write("retired")
    assert writes == ["todos-retired.md"]
    assert (folder / "todos-index.md").read_text() == aligned
    assert "| T2 | done |" in (folder / "todos-retired.md").read_text()


def test_a_file_that_would_not_change_is_not_written(thread, seed, writes):
    seed("todos-index.md", todo("T1"))
    with changing_kind(thread, "todos") as (_, indexes):
        indexes.write("live", "retired")
    assert writes == []


def test_one_file_can_be_written_twice(thread, folder, writes):
    with changing_kind(thread, "todos") as (_, indexes):
        indexes.put("live", todo("T1"))
        indexes.write("live")
        indexes.put("live", todo("T2"))
        indexes.write("live")
    assert writes == ["todos-index.md", "todos-index.md"]
    text = (folder / "todos-index.md").read_text()
    assert "| T1 |" in text and "| T2 |" in text


def test_the_readme_lists_the_todos(thread, folder, writes):
    with changing_kind(thread, "todos") as (_, indexes):
        indexes.put("live", todo("T1", "next"))
        indexes.write_readme()
        indexes.write_readme()
    assert writes == ["README.md"]
    assert "- T1 [t1](./todos/t1.md)" in (folder / "README.md").read_text()


@pytest.mark.parametrize("kind", ["decisions", "artifacts", "sessions"])
def test_other_kinds_have_no_part_of_the_readme(thread, put, writes, kind):
    put("README.md", "# No sections\n")
    with changing_kind(thread, kind) as (_, indexes):
        indexes.check_readme()
        indexes.write_readme()
    assert writes == []


def test_a_todo_change_needs_a_todos_heading(thread, put, refused):
    put("README.md", "# Thread: t\n")
    with refused("README_UNREADABLE"), changing_kind(thread, "todos"):
        pass
    with changing_kind(thread, "decisions") as (_, indexes):
        assert indexes.rows("live") == []


def test_a_damaged_file_of_the_kind_stops_the_change(thread, folder, refused):
    with (folder / "decisions-retired.md").open("a") as file:
        file.write("stray\n")
    with refused("INDEX_UNREADABLE") as info, changing_kind(thread, "decisions"):
        pass
    assert info.value.details == {"file": "decisions-retired.md", "lines": [(3, "stray")]}


def test_an_index_that_is_not_text(of, put, refused):
    put("todos-retired.md", b"\0\1")
    with refused("INDEX_UNREADABLE") as info:
        of("todos")
    assert info.value.details == {"file": "todos-retired.md", "lines": []}


@pytest.mark.parametrize("name", ["decisions-index.md", "decisions-retired.md"])
def test_a_missing_index(thread, of, folder, refused, name):
    (folder / name).unlink()
    details = {"file": name, "lines": []}
    with refused("INDEX_UNREADABLE") as info:
        of("decisions")
    assert info.value.details == details
    with refused("INDEX_UNREADABLE") as info, changing_kind(thread, "decisions"):
        pass
    assert info.value.details == details


def test_a_thread_that_is_gone(thread, of, folder, refused):
    shutil.rmtree(folder)
    with refused("NO_SUCH_THREAD"):
        of("todos")
    with refused("NO_SUCH_THREAD"), changing_kind(thread, "todos"):
        pass


@pytest.mark.parametrize("kind", ["todos", "decisions", "artifacts", "sessions"])
def test_a_change_to_a_thread_without_a_readme(thread, folder, refused, kind):
    # The indexes are all there, so holding them says nothing about the README.
    (folder / "README.md").unlink()
    with refused("NO_SUCH_THREAD") as info, changing_kind(thread, kind):
        pass
    assert info.value.details == {"thread": "t"}
