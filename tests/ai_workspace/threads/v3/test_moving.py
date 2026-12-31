"""Moving files and folders together with the rows that link to them."""

import pytest
from ai_workspace.threads.v3 import Changed, add_todo, find_label, move, point_at
from ai_workspace.threads.v3.table import Row


def started_todo(thread, put) -> str:
    """Add T1, a started todo, for `todos/a.md`, and return its link."""
    link = put("todos/a.md", "# A\n")
    add_todo(thread, "A", link=link, state="started")
    return link


def without_todos(folder) -> None:
    """Take the Todos heading out of the README."""
    readme = folder / "README.md"
    readme.write_text(readme.read_text().replace("## Todos", "## Tasks"))


def artifact(label: str, path: str, *, state: str = "", read_when: str = "") -> Row:
    link = f"./{path}"
    return Row(label, label, link, state=state, read_when=read_when, added="2026-01-01")


def test_moving_the_file_of_a_started_todo(thread, folder, put, writes):
    started_todo(thread, put)
    writes.clear()
    done = move(thread, "todos/a.md", "todos/2026/b.md")
    assert writes == ["todos/a.md", "todos-index.md", "README.md"]
    assert not (folder / "todos/a.md").exists()
    assert (folder / "todos/2026/b.md").read_text() == "# A\n"
    [entry] = done.entries
    assert (entry.kind, entry.place) == ("todos", "live")
    assert (entry.row.label, entry.row.link) == ("T1", "./todos/2026/b.md")
    assert find_label(thread, "T1") == entry
    assert "- T1 [A](./todos/2026/b.md)" in (folder / "README.md").read_text()


def test_moving_a_backlog_todo_leaves_the_readme_unread(thread, folder, put, writes):
    add_todo(thread, "A", link=put("todos/a.md", "# A\n"), state="backlog")
    without_todos(folder)
    writes.clear()
    move(thread, "todos/a.md", "todos/b.md")
    assert writes == ["todos/a.md", "todos-index.md"]


def test_a_shown_todo_needs_a_readme_that_can_be_rewritten(thread, folder, put, refused):
    started_todo(thread, put)
    without_todos(folder)
    with refused("README_UNREADABLE"):
        move(thread, "todos/a.md", "todos/b.md")


def test_moving_a_folder_moves_every_row_in_it(thread, folder, put, seed, writes):
    put("artifacts/site/index.md", "# Site\n")
    put("artifacts/site/a (1).md", "# One\n")
    put("artifacts/site/b.md", "# Two\n")
    put("artifacts/site-old/x.md", "# Old\n")
    seed("artifacts-starred.md", artifact("A2", "artifacts/site/a (1).md", read_when="Always"))
    seed(
        "artifacts-index.md",
        artifact("A1", "artifacts/site"),
        artifact("A4", "artifacts/site-old/x.md"),
    )
    seed("artifacts-retired.md", artifact("A3", "artifacts/site/b.md", state="stale"))
    writes.clear()
    done = move(thread, "artifacts/site", "artifacts/web")
    # The file that counts for a label is written last.
    assert writes == [
        "artifacts/site",
        "artifacts-retired.md",
        "artifacts-index.md",
        "artifacts-starred.md",
    ]
    assert [(e.place, e.row.label, e.row.link) for e in done.entries] == [
        ("starred", "A2", "./artifacts/web/a (1).md"),
        ("live", "A1", "./artifacts/web"),
        ("retired", "A3", "./artifacts/web/b.md"),
    ]
    for entry in done.entries:
        assert find_label(thread, entry.row.label) == entry
    assert find_label(thread, "A4").row.link == "./artifacts/site-old/x.md"
    assert (folder / "artifacts/web/a (1).md").exists()
    assert (folder / "artifacts/site-old/x.md").exists()
    assert not (folder / "artifacts/site").exists()


@pytest.mark.parametrize(
    ("path", "to"),
    [
        ("attachments/a.pdf", "artifacts/a.pdf"),
        ("attachments/more", "artifacts/more"),
    ],
)
def test_moving_what_has_no_row(thread, folder, put, writes, path, to):
    put("attachments/a.pdf", b"\x00pdf")
    put("attachments/more/b.txt", "b\n")
    without_todos(folder)
    writes.clear()
    assert move(thread, path, to) == Changed()
    assert writes == [path]
    assert (folder / to).exists()
    assert not (folder / path).exists()


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "memory.md",
        "schema-version",
        "todos-index.md",
        "todos",
        "attachments",
    ],
)
def test_what_belongs_to_the_thread_is_not_movable(thread, put, refused, path):
    put("memory.md", "Notes\n")
    put("todos/a.md", "# A\n")
    put("attachments/a.pdf", "a\n")
    with refused("NOT_MOVABLE") as info:
        move(thread, f"./{path}", "artifacts/x")
    assert info.value.details == {"path": f"./{path}"}


@pytest.mark.parametrize(
    ("path", "to", "code"),
    [
        ("todos/a.md", "artifacts/a.md", "WRONG_FOLDER"),
        ("todos", "artifacts/todos", "NOT_MOVABLE"),
        ("todos/deep", "artifacts/deep", "WRONG_FOLDER"),
        ("todos/none.md", "todos/b.md", "MISSING"),
        ("../t2/a.md", "todos/b.md", "OUTSIDE_THREAD"),
        ("todos/a.md", "/tmp/b.md", "OUTSIDE_THREAD"),
        ("todos/a.md", "todos/other.md", "EXISTS"),
        ("todos/a.md", "todos/deep", "EXISTS"),
        ("todos/a.md", "todos/a.md", "EXISTS"),
        ("todos/a.md", "todos/other.md/b.md", "EXISTS"),
        ("artifacts/site", "artifacts/site/old", "INTO_ITSELF"),
        ("todos/a.md", "todos/gone.md", "ALREADY_INDEXED"),
        ("todos/a.md", "todos/b\nc.md", "UNREPRESENTABLE"),
    ],
)
def test_refused_moves(thread, put, refused, path, to, code):
    started_todo(thread, put)
    put("todos/other.md", "# Other\n")
    add_todo(thread, "Deep", link=put("todos/deep/d.md", "# Deep\n"), state="backlog")
    gone = put("todos/gone.md", "# Gone\n")
    add_todo(thread, "Gone", link=gone, state="backlog")
    thread.storage.delete(thread.key(gone), thread.storage.read(thread.key(gone)).version)
    put("artifacts/site/index.md", "# Site\n")
    with refused(code):
        move(thread, path, to)


def test_a_move_that_stops_between_indexes_is_finished_by_pointing_the_row(
    thread, folder, put, seed, fail_write
):
    put("artifacts/a.md", "# A\n")
    seed("artifacts-starred.md", artifact("A1", "artifacts/a.md", read_when="Always"))
    seed("artifacts-retired.md", artifact("A1", "artifacts/a.md", state="stale"))
    fail_write("artifacts-starred.md")
    with pytest.raises(OSError):
        move(thread, "artifacts/a.md", "artifacts/b.md")
    point_at(thread, "A1", "artifacts/b.md")
    for name in ("artifacts-starred.md", "artifacts-retired.md"):
        assert "(./artifacts/b.md)" in (folder / name).read_text()


def test_a_damaged_index_of_another_kind_refuses_a_move(thread, put, refused):
    started_todo(thread, put)
    put("decisions-index.md", "not a table\n")
    with refused("INDEX_UNREADABLE") as info:
        move(thread, "todos/a.md", "todos/b.md")
    assert info.value.details["file"] == "decisions-index.md"
