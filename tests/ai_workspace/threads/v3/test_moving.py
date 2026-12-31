"""Moving files and folders together with the rows that link to them."""

import os
from pathlib import Path

import pytest
from ai_workspace.threads.v3 import Changed, add_todo, find_label, move, point_at
from ai_workspace.threads.v3.table import Row
from mddb.keys import Workspaces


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


@pytest.mark.parametrize("to", ["todos", "decisions", "attachments", "Attachments"])
def test_nothing_is_moved_to_the_name_of_a_folder_that_is_not_there_yet(
    thread, put, refused, to
):
    put("artifacts/x.md", "# X\n")
    with refused("NOT_MOVABLE") as info:
        move(thread, "artifacts/x.md", to)
    assert info.value.details == {"path": f"./{to}"}


@pytest.mark.parametrize("path", ["readme.md", "Todos-Index.md", "ATTACHMENTS"])
def test_another_spelling_of_the_threads_own_names_is_not_movable(thread, refused, path):
    with refused("NOT_MOVABLE"):
        move(thread, path, "artifacts/x")


@pytest.mark.parametrize(
    ("row", "path", "to"),
    [
        ("artifacts/gone.md", "attachments/other.md", "artifacts/gone.md"),
        ("artifacts//gone.md", "attachments/other.md", "artifacts/gone.md"),
        ("artifacts/gone/a.md", "attachments/more", "artifacts/gone"),
        ("artifacts/Gone.md", "attachments/other.md", "artifacts/gone.md"),
    ],
)
def test_nothing_is_moved_to_where_a_row_already_leads(
    thread, put, seed, refused, row, path, to
):
    put("attachments/other.md", "# Other\n")
    put("attachments/more/a.md", "# More\n")
    seed("artifacts-index.md", artifact("A1", row))
    with refused("ALREADY_INDEXED") as info:
        move(thread, path, to)
    assert info.value.details["label"] == "A1"


@pytest.mark.parametrize(
    ("row", "moved"),
    [
        ("artifacts//site/a.md", "./artifacts/web/a.md"),
        ("artifacts/./site/", "./artifacts/web"),
        ("artifacts/old/../site/a.md", "./artifacts/web/a.md"),
    ],
)
def test_a_hand_typed_spelling_of_a_link_is_moved(thread, put, seed, row, moved):
    put("artifacts/site/a.md", "# A\n")
    seed("artifacts-index.md", artifact("A1", row))
    move(thread, "artifacts/site", "artifacts/web")
    assert find_label(thread, "A1").row.link == moved


def test_names_that_differ_in_case_are_different_files_where_the_disk_says_so(
    thread, folder, put, seed
):
    put("artifacts/site/a.md", "# A\n")
    put("artifacts/Site/a.md", "# Other\n")
    if len(list((folder / "artifacts").iterdir())) == 1:
        pytest.skip("this disk does not tell the two apart")
    seed("artifacts-index.md", artifact("A1", "artifacts/Site/a.md"))
    assert move(thread, "artifacts/site", "artifacts/web") == Changed()


@pytest.mark.parametrize(
    ("row", "path"),
    [
        ("artifacts/.Notes.md", "artifacts/.notes.md"),
        ("artifacts/node_modules/A.md", "artifacts/node_modules/a.md"),
        ("artifacts/.Site/a.md", "artifacts/.site"),
    ],
)
def test_names_that_differ_in_case_stay_apart_where_a_listing_skips_them(
    thread, folder, put, seed, row, path
):
    moved = put(f"{path}/a.md" if path.endswith("site") else path, "# Moved\n")
    put(row, "# Kept\n")
    if (folder / moved).read_text() == "# Kept\n":
        pytest.skip("this disk does not tell the two apart")
    seed("artifacts-index.md", artifact("A1", row))
    assert move(thread, path, "artifacts/x") == Changed()
    assert find_label(thread, "A1").row.link == f"./{row}"


def _as_listed(path: Path) -> Path:
    """`path` with each name spelled as its folder lists it."""
    real = Path(path.anchor)
    for part in path.parts[1:]:
        names = os.listdir(real) if real.is_dir() else []
        if part not in names:
            part = next((n for n in names if n.casefold() == part.casefold()), part)
        real /= part
    return real


@pytest.fixture
def folding_disk(monkeypatch):
    """Storage takes names that differ only in case for one file, as on macOS."""
    for name in ("path", "entry"):
        original = getattr(Workspaces, name)
        monkeypatch.setattr(
            Workspaces,
            name,
            lambda places, key, original=original: _as_listed(original(places, key)),
        )


@pytest.mark.parametrize(
    ("row", "path"),
    [
        ("artifacts/site/a.md", "artifacts/Site"),
        ("artifacts/Site/a.md", "artifacts/site"),
        ("artifacts/SITE/A.md", "artifacts/site/a.md"),
    ],
)
def test_a_row_that_spells_the_moved_path_in_another_case_follows_it(
    thread, folder, put, seed, folding_disk, row, path
):
    put("artifacts/site/a.md", "# A\n")
    seed("artifacts-index.md", artifact("A1", row))
    to = "artifacts/web.md" if path.endswith(".md") else "artifacts/web"
    [entry] = move(thread, path, to).entries
    # A moved folder keeps the name of the file in it.
    link = "./artifacts/web.md" if to.endswith(".md") else "./artifacts/web/a.md"
    assert entry.row.link == link
    assert (folder / entry.row.link).read_text() == "# A\n"


@pytest.mark.parametrize("path", ["readme.md", "Memory.md"])
def test_the_threads_own_files_are_safe_on_a_disk_that_ignores_case(
    thread, put, refused, folding_disk, path
):
    put("memory.md", "Notes\n")
    with refused("NOT_MOVABLE"):
        move(thread, path, "artifacts/x.md")


@pytest.mark.parametrize("end", [" ", "\u00a0", "\x1f"])
def test_a_new_name_that_ends_in_a_space_is_kept_in_the_row(thread, folder, put, end):
    add_todo(thread, "A", link=put("todos/a.md", "# A\n"), state="next")
    [entry] = move(thread, "todos/a.md", f"todos/a{end}").entries
    assert entry.row.link == f"./todos/a{end}"
    assert (folder / f"todos/a{end}").exists()
    assert find_label(thread, "T1") == entry
