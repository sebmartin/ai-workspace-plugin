"""Adding, moving and ordering todos."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest
from ai_workspace.threads.v3.adding import existing, slugify
from ai_workspace.threads.v3.indexes import changing_kind
from ai_workspace.threads.v3.readme import with_todos
from ai_workspace.threads.v3.table import Row, files_of, parse
from ai_workspace.threads.v3.thread import Thread
from ai_workspace.threads.v3.todos import add_todo, order_todos, set_todo_state
from mddb import LocalFiles

LIB = Path(__file__).resolve().parents[4] / "lib"


def rows_of(folder: Path) -> list[Row]:
    return list(parse(files_of("todos")[0], (folder / "todos-index.md").read_text()).rows)


def order_of(folder: Path) -> list[tuple[str, str]]:
    return [(row.label, row.state) for row in rows_of(folder)]


def titled(line: str) -> str:
    return f"---\n{line}\n---\n# Body\n"


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Fix the login page", "fix-the-login-page"),
        ("Réunion at the Café!", "reunion-at-the-cafe"),
        ("a" * 60, "a" * 48),
        ("word " * 20, "-".join(["word"] * 9)),
        ("???", "untitled"),
    ],
)
def test_the_name_made_from_a_title(text, slug):
    assert slugify(text) == slug


def test_text_becomes_a_file_a_row_and_a_line(thread, folder, writes):
    done = add_todo(
        thread, "Fix the login page", text="# Fix\n", state="next", added=date(2026, 12, 20)
    )
    [entry] = done.entries
    name = f"{date.today():%Y%m%d}-fix-the-login-page.md"
    assert (entry.row.label, entry.row.link) == ("T1", f"./todos/{name}")
    assert (folder / "todos" / name).read_text() == "# Fix\n"
    assert writes == [f"todos/{name}", "todos-index.md", "README.md"]
    row = f"| T1 | next | [Fix the login page](./todos/{name}) | 2026-12-20 |"
    assert row in (folder / "todos-index.md").read_text()
    assert f"- T1 [Fix the login page](./todos/{name})" in (folder / "README.md").read_text()

    again = add_todo(thread, "Fix the login page", text="")
    third = add_todo(thread, "Fix the login page", text="")
    stem = name.removesuffix(".md")
    assert again.entries[0].row.link == f"./todos/{stem}-2.md"
    assert third.entries[0].row.link == f"./todos/{stem}-3.md"
    assert (folder / "todos" / name).read_text() == "# Fix\n"


def test_a_name_that_only_a_row_holds_is_not_taken_again(thread, folder):
    first = add_todo(thread, "Gone", text="x").entries[0].row
    (folder / first.link).unlink()
    second = add_todo(thread, "Gone", text="y").entries[0].row
    assert second.link == first.link.replace(".md", "-2.md")


def test_text_is_written_as_given(thread, folder):
    text = "\ufeffone\r\ntwo\nthree"
    link = add_todo(thread, "Bytes", text=text).entries[0].row.link
    assert (folder / link).read_bytes() == text.encode()


def test_text_goes_to_the_path_given(thread, folder, writes):
    done = add_todo(thread, "Named", link="todos/my file (1).md", text="x")
    assert done.entries[0].row.link == "./todos/my file (1).md"
    assert (folder / "todos" / "my file (1).md").read_text() == "x"
    assert writes == ["todos/my file (1).md", "todos-index.md", "README.md"]
    assert "(./todos/my%20file%20%281%29.md)" in (folder / "todos-index.md").read_text()
    assert rows_of(folder) == [done.entries[0].row]


def test_an_existing_file_gets_a_row_and_is_left_alone(thread, put, folder, writes):
    link = put("todos/a.md", "# A\n")
    done = add_todo(thread, "A", link=link)
    assert done.entries[0].row.link == "./todos/a.md"
    assert done.title_problem == ""
    assert writes == ["todos-index.md", "README.md"]


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"link": "./artifacts/a.md"}, "WRONG_FOLDER"),
        ({"link": "./todos"}, "WRONG_FOLDER"),
        ({"link": "./todos/none.md"}, "MISSING"),
        ({"link": "./todos/sub"}, "MISSING"),
        ({"link": "./todos/sub", "text": "x"}, "EXISTS"),
        ({"link": "../a.md"}, "OUTSIDE_THREAD"),
        ({"link": "./todos/a\nb.md"}, "UNREPRESENTABLE"),
        ({"link": "./todos/a.md", "text": "x"}, "EXISTS"),
        ({"link": "./todos/used.md"}, "ALREADY_INDEXED"),
        ({"link": "./todos/used.md", "text": "x"}, "EXISTS"),
        ({"link": "./todos/dangling.md", "text": "x"}, "ALREADY_INDEXED"),
        ({}, "LINK_REQUIRED"),
        ({"link": "https://x.org", "text": "x"}, "WRONG_FOLDER"),
        ({"link": "https://x.org", "title": ""}, "UNREPRESENTABLE"),
        ({"link": "https://x.org/a\nb"}, "UNREPRESENTABLE"),
        ({"link": "./todos/a.md", "state": "done"}, "STATE_UNKNOWN"),
        ({"link": "./todos/a.md", "place": "after:T99"}, "NO_SUCH_ENTRY"),
        ({"link": "./todos/a.md", "title": "a|b"}, "UNREPRESENTABLE"),
        ({"text": "x", "title": "a|b"}, "UNREPRESENTABLE"),
    ],
)
def test_a_refused_todo_changes_nothing(thread, put, seed, refused, arguments, code):
    put("todos/a.md", "# A\n")
    put("todos/used.md", "# Used\n")
    put("artifacts/a.md", "# A\n")
    put("todos/sub/notes.md", "# Notes\n")
    seed(
        "todos-index.md",
        Row("T1", "Used", "./todos/used.md", state="backlog"),
        Row("T2", "Dangling", "./todos/dangling.md", state="backlog"),
    )
    with refused(code):
        add_todo(thread, **{"title": "New", **arguments})


def test_only_an_artifact_may_be_a_folder(thread, put, refused):
    for kind in ("todos", "decisions", "artifacts"):
        put(f"{kind}/sub/notes.md", "# Notes\n")
    for kind in ("todos", "decisions"):
        with changing_kind(thread, kind) as (docs, indexes), refused("MISSING"):
            existing(docs, thread.root, indexes, f"{kind}/sub")
    with changing_kind(thread, "artifacts") as (docs, indexes):
        link = existing(docs, thread.root, indexes, "artifacts/sub")
    assert link == "./artifacts/sub"


def test_a_binary_file_can_be_a_todo(thread, put):
    link = put("todos/scan.pdf", b"%PDF\0")
    assert add_todo(thread, "Scan", link=link).entries[0].row.link == "./todos/scan.pdf"


def test_what_a_refusal_says(thread, put, seed, refused):
    put("todos/used.md", "# Used\n")
    seed("todos-retired.md", Row("T4", "Used", "./todos/used.md", state="done"))
    with refused("ALREADY_INDEXED") as info:
        add_todo(thread, "Again", link="todos/used.md")
    assert info.value.details == {"label": "T4", "title": "Used", "path": "./todos/used.md"}
    with refused("WRONG_FOLDER") as info:
        add_todo(thread, "A", link="./artifacts/a.md")
    assert info.value.details == {"path": "./artifacts/a.md", "folder": "todos"}
    with refused("MISSING") as info:
        add_todo(thread, "A", link="./todos/none.md")
    assert info.value.details == {"path": "./todos/none.md"}


def test_the_title_in_the_file_wins_unless_it_was_cut(thread, put, refused):
    link = put("todos/a.md", titled('title: "From file"'))
    done = add_todo(thread, "Given", link=link)
    assert (done.entries[0].row.title, done.title_problem) == ("From file", "")

    link = put("todos/b.md", titled("title: Fix login #12"))
    done = add_todo(thread, "Fix login #12", link=link)
    assert done.entries[0].row.title == "Fix login #12"
    assert done.title_problem == "TITLE_UNQUOTED_HASH"

    done = add_todo(thread, "Given", text=titled('title: "In the text"'))
    assert done.entries[0].row.title == "In the text"
    assert done.entries[0].row.link.endswith("-in-the-text.md")

    link = put("todos/c.md", "# C\n")
    with refused("UNREPRESENTABLE") as info:
        add_todo(thread, link=link)
    assert info.value.details["field"] == "title"


def test_two_todos_may_have_one_url(thread, folder, writes):
    url = "https://x.org/a (1)|b"
    first = add_todo(thread, "One", link=url).entries[0].row
    second = add_todo(thread, "Two", link=url).entries[0].row
    assert first.link == second.link == "https://x.org/a%20%281%29%7Cb"
    assert rows_of(folder) == [second, first]
    assert writes == ["todos-index.md", "README.md"] * 2


def test_a_todo_is_added_today_in_the_backlog_unless_told(thread, folder):
    done = add_todo(thread, "A", link="https://x.org")
    row = done.entries[0].row
    assert (row.state, row.added) == ("backlog", date.today().isoformat())
    add_todo(thread, "B", link="https://x.org")
    add_todo(thread, "C", link="https://x.org", place="end")
    add_todo(thread, "D", link="https://x.org", place="before:T1")
    assert [row.label for row in rows_of(folder)] == ["T2", "T4", "T1", "T3"]


def test_the_sixth_next_todo_is_reported(thread):
    done = [add_todo(thread, "A", link="https://x.org", state="next") for _ in range(7)]
    assert [change.next for change in done] == [0, 0, 0, 0, 0, 6, 0]


def test_changing_a_state_leaves_the_file_alone(thread, put, folder, writes):
    text = b"---\r\nstate: x\r\n---\r\n# A\r\n"
    add_todo(thread, "A", link=put("todos/a.md", text))
    writes.clear()
    done = set_todo_state(thread, "T1", "started")
    assert (folder / "todos" / "a.md").read_bytes() == text
    assert writes == ["todos-index.md", "README.md"]
    assert done.entries[0].row.state == "started"
    assert order_of(folder) == [("T1", "started")]
    assert "- T1 [A](./todos/a.md)" in (folder / "README.md").read_text()

    writes.clear()
    set_todo_state(thread, "T1", "started")
    assert writes == []


def test_leaving_next_empty_is_reported(thread):
    add_todo(thread, "A", link="https://x.org", state="next")
    add_todo(thread, "B", link="https://x.org")
    assert set_todo_state(thread, "T1", "parked").next_empty


@pytest.mark.parametrize(
    ("label", "state", "code"),
    [
        ("T1", "done", "STATE_UNKNOWN"),
        ("T9", "next", "NO_SUCH_ENTRY"),
        ("T2", "next", "NO_SUCH_ENTRY"),
    ],
)
def test_a_refused_state_changes_nothing(thread, seed, refused, label, state, code):
    seed("todos-index.md", Row("T1", "A", "https://x.org", state="backlog"))
    seed("todos-retired.md", Row("T2", "B", "https://x.org", state="done"))
    with refused(code):
        set_todo_state(thread, label, state)


def test_an_anchor_takes_the_todos_into_its_tier(thread, folder, writes):
    add_todo(thread, "A", link="https://x.org", state="next")
    add_todo(thread, "B", link="https://x.org", state="parked")
    add_todo(thread, "C", link="https://x.org", state="backlog")
    writes.clear()
    done = order_todos(thread, ["T3", "T2"], "before:T1")
    assert [(e.row.label, e.row.state) for e in done.entries] == [("T3", "next"), ("T2", "next")]
    assert order_of(folder) == [("T3", "next"), ("T2", "next"), ("T1", "next")]
    assert writes == ["todos-index.md", "README.md"]
    text = (folder / "README.md").read_text()
    assert with_todos(text, rows_of(folder)) == text


@pytest.mark.parametrize(
    ("labels", "code", "details"),
    [
        ([], "IDS_REQUIRED", {}),
        (["T1", "T2", "T1"], "DUPLICATE_ID", {"labels": ["T1"]}),
        (["T1", "T9"], "NO_SUCH_ENTRY", {"label": "T9"}),
    ],
)
def test_a_refused_order_changes_nothing(thread, refused, labels, code, details):
    add_todo(thread, "A", link="https://x.org")
    add_todo(thread, "B", link="https://x.org")
    with refused(code) as info:
        order_todos(thread, labels)
    assert info.value.details == details


_ADD_ONE = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from ai_workspace.threads.v3.thread import Thread
from ai_workspace.threads.v3.todos import add_todo
from mddb import LocalFiles

storage = LocalFiles({"workspace": Path(sys.argv[2])}, links=("threads",), lock_timeout=60)
print("ready", flush=True)
sys.stdin.readline()
add_todo(Thread(storage, "workspace/threads/t"), "Same", text="x", state="next")
"""


def test_ten_todos_at_once(thread, workspace, folder):
    def add(_):
        storage = LocalFiles({"workspace": workspace}, links=("threads",), lock_timeout=60)
        add_todo(Thread(storage, thread.root), "Same", text="x", state="next")

    command = [sys.executable, "-c", _ADD_ONE, str(LIB), str(workspace)]
    others = [
        subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        for _ in range(5)
    ]
    for other in others:
        assert other.stdout is not None
        assert other.stdout.readline() == "ready\n"
    with ThreadPoolExecutor(5) as pool:
        for other in others:
            assert other.stdin is not None
            other.stdin.write("go\n")
            other.stdin.flush()
        list(pool.map(add, range(5)))
    for other in others:
        other.communicate(timeout=120)
        assert other.returncode == 0

    rows = rows_of(folder)
    assert sorted(int(row.label[1:]) for row in rows) == list(range(1, 11))
    assert len({row.link for row in rows}) == 10
    text = (folder / "README.md").read_text()
    assert with_todos(text, rows) == text


def test_windows_line_endings_are_kept(thread, folder):
    files = [folder / "README.md", folder / "todos-index.md"]
    for file in files:
        file.write_bytes(file.read_bytes().replace(b"\n", b"\r\n"))
    add_todo(thread, "A", link="https://x.org", state="next")
    for file in files:
        data = file.read_bytes()
        assert data.count(b"\r\n") == data.count(b"\n")
    assert b"| T1 | next | [A](https://x.org) |" in (folder / "todos-index.md").read_bytes()
    assert b"- T1 [A](https://x.org)\r\n" in (folder / "README.md").read_bytes()
