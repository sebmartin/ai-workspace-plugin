"""Renaming entries, copying titles, pointing rows at files and removing rows."""

import threading

import pytest
from ai_workspace.threads.v3 import (
    Changed,
    add_todo,
    bring_back,
    copy_title,
    find_label,
    list_artifact,
    log_decision,
    point_at,
    remove_row,
    rename,
    retire,
    star_artifact,
)
from ai_workspace.threads.v3.table import Row
from mddb import Refused
from mddb.local import _Commands


def titled(line: str) -> str:
    return f"---\n{line}\n---\n# Body\n"


def todo_file(thread, put, text: str, state: str = "next") -> str:
    """Add T1 for the file `todos/a.md` holding `text`, and return its link."""
    link = put("todos/a.md", text)
    add_todo(thread, "Old", link=link, state=state)
    return link


@pytest.mark.parametrize("state", ["started", "next"])
def test_renaming_a_shown_todo(thread, folder, put, writes, state):
    todo_file(thread, put, titled("title: Old"), state)
    writes.clear()
    done = rename(thread, "T1", "  Fix login #12 ")
    assert writes == ["todos/a.md", "todos-index.md", "README.md"]
    assert (folder / "todos/a.md").read_text() == titled('title: "Fix login #12"')
    [entry] = done.entries
    assert (entry.place, entry.row.label, entry.row.title) == ("live", "T1", "Fix login #12")
    assert find_label(thread, "T1") == entry
    assert "- T1 [Fix login #12](./todos/a.md)" in (folder / "README.md").read_text()
    assert done.file_unchanged == ()


def test_renaming_a_backlog_todo_leaves_the_readme(thread, put, writes):
    todo_file(thread, put, titled("title: Old"), "backlog")
    writes.clear()
    rename(thread, "T1", "New")
    assert writes == ["todos/a.md", "todos-index.md"]


@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("artifacts/data.json", b'{"title": "Old"}\n'),
        ("artifacts/plain.md", b"# Old\n"),
        ("artifacts/image.bin", b"\x00\x01"),
        ("artifacts/site/index.md", titled("title: Old").encode()),
    ],
)
def test_renaming_what_has_no_title_to_set(thread, folder, put, writes, path, content):
    link = put(path, content)
    if "site" in path:
        link = "./artifacts/site"
    list_artifact(thread, link, "Old")
    writes.clear()
    done = rename(thread, "A1", "New")
    assert writes == ["artifacts-index.md"]
    assert done.file_unchanged == ()
    assert done.entries[0].row.title == "New"
    assert (folder / path).read_bytes() == content


def test_renaming_an_entry_whose_file_is_gone(thread, folder, put, writes):
    todo_file(thread, put, titled("title: Old"))
    (folder / "todos/a.md").unlink()
    writes.clear()
    assert rename(thread, "T1", "New").file_unchanged == ()
    assert writes == ["todos-index.md", "README.md"]


def test_renaming_a_url_todo(thread, writes):
    add_todo(thread, "Old", link="https://example.com/issues/1", state="next")
    writes.clear()
    assert rename(thread, "T1", "New").file_unchanged == ()
    assert writes == ["todos-index.md", "README.md"]


def test_renaming_a_file_with_a_broken_block(thread, folder, put, writes):
    todo_file(thread, put, titled("a: b: c"))
    writes.clear()
    done = rename(thread, "T1", "New")
    assert done.file_unchanged == ("./todos/a.md",)
    assert done.entries[0].row.title == "New"
    assert writes == ["todos-index.md", "README.md"]
    assert (folder / "todos/a.md").read_text() == titled("a: b: c")


def test_renaming_a_retired_entry(thread, folder, put, writes):
    todo_file(thread, put, titled("title: Old"))
    retire(thread, "T1", "done")
    writes.clear()
    [entry] = rename(thread, "T1", "New").entries
    assert (entry.place, entry.row.state, entry.row.title) == ("retired", "done", "New")
    assert writes == ["todos/a.md", "todos-retired.md"]
    assert (folder / "todos/a.md").read_text() == titled('title: "New"')


def test_renaming_a_starred_artifact(thread, put, writes):
    list_artifact(thread, put("artifacts/a.md", "x\n"), "Old")
    star_artifact(thread, "A1", "when planning")
    writes.clear()
    [entry] = rename(thread, "A1", "New").entries
    assert (entry.place, entry.row.read_when) == ("starred", "when planning")
    assert writes == ["artifacts-starred.md"]


@pytest.mark.parametrize(
    ("label", "title", "code"),
    [("T1", "a|b", "UNREPRESENTABLE"), ("T1", "  ", "UNREPRESENTABLE"),
     ("T9", "New", "NO_SUCH_ENTRY"), ("nonsense", "New", "NO_SUCH_ENTRY")],
)
def test_a_rename_that_is_refused(thread, put, refused, label, title, code):
    todo_file(thread, put, titled("title: Old"))
    with refused(code):
        rename(thread, label, title)


@pytest.mark.parametrize("state", ["next", "backlog"])
def test_a_changed_title_reaches_the_row(thread, folder, put, writes, state):
    link = todo_file(thread, put, titled("title: Old"), state)
    put(link, titled("title: New"))
    writes.clear()
    done = copy_title(thread, "todos/a.md")
    assert [(e.row.label, e.row.title) for e in done.entries] == [("T1", "New")]
    assert done.title_problem == ""
    readme = ["README.md"] if state == "next" else []
    assert writes == ["todos-index.md", *readme]
    assert find_label(thread, "T1") == done.entries[0]


@pytest.mark.parametrize("text", [titled("title: Old"), "# No title\n", titled("title: []")])
def test_a_write_that_changes_no_title(thread, put, writes, text):
    put(todo_file(thread, put, titled("title: Old")), text)
    writes.clear()
    assert copy_title(thread, "./todos/a.md") == Changed()
    assert writes == []


@pytest.mark.parametrize("path", ["todos/other.md", "todos/gone.md", "todos"])
def test_a_path_without_a_row(thread, put, writes, path):
    put("todos/other.md", titled("title: Other"))
    assert copy_title(thread, path) == Changed()
    assert writes == []


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("title: Fix login #12", "TITLE_UNQUOTED_HASH"),
        ('title: "a|b"', "UNREPRESENTABLE"),
        ("a: b: c", "FRONTMATTER_UNPARSEABLE"),
    ],
)
def test_a_title_that_cannot_be_used(thread, put, writes, line, problem):
    put(todo_file(thread, put, titled("title: Old")), titled(line))
    writes.clear()
    done = copy_title(thread, "todos/a.md")
    assert done.title_problem == problem
    assert [e.row.title for e in done.entries] == ["Old"]
    assert writes == []


@pytest.mark.parametrize(
    "path", ["memory.md", "README.md", "todos-index.md", "attachments/a.md"]
)
def test_a_path_that_no_row_can_have(thread, put, monkeypatch, path):
    put("attachments/a.md", titled("title: A"))

    def hold(*keys):
        raise AssertionError(f"{keys} were locked")

    monkeypatch.setattr(thread.storage, "hold", hold)
    assert copy_title(thread, path) == Changed()


def test_a_session_takes_its_files_title(thread, put, seed, writes):
    link = put("sessions/20260101-1000-a.md", titled("title: New"))
    seed("sessions-index.md", Row("S1", "Old", link, added="2026-01-01"))
    writes.clear()
    assert copy_title(thread, link).entries[0].row.title == "New"
    assert writes == ["sessions-index.md"]


def test_a_retired_entry_takes_its_files_title(thread, put, writes):
    link = todo_file(thread, put, titled("title: Old"))
    retire(thread, "T1", "done")
    put(link, titled("title: New"))
    writes.clear()
    [entry] = copy_title(thread, link).entries
    assert (entry.place, entry.row.title) == ("retired", "New")
    assert writes == ["todos-retired.md"]


def test_pointing_a_row_at_another_file(thread, folder, put, writes):
    add_todo(thread, "First", text="x\n", state="next")
    todo_file(thread, put, "x\n")
    add_todo(thread, "Third", text="x\n", state="next")
    before = find_label(thread, "T2").row
    link = put("todos/b c.md", titled("title: Not taken"))
    writes.clear()
    [entry] = point_at(thread, "T2", "todos/b c.md").entries
    assert entry.row == Row("T2", "Old", link, state="next", added=before.added)
    assert entry.place == "live"
    assert find_label(thread, "T2") == entry
    assert writes == ["todos-index.md", "README.md"]
    lines = (folder / "todos-index.md").read_text().splitlines()
    assert [line.split("|")[1].strip() for line in lines[2:]] == ["T1", "T2", "T3"]
    assert "- T2 [Old](./todos/b%20c.md)" in (folder / "README.md").read_text()


def test_pointing_a_retired_row(thread, put, writes):
    todo_file(thread, put, "x\n")
    retire(thread, "T1", "done")
    link = put("todos/b.md", "x\n")
    writes.clear()
    [entry] = point_at(thread, "T1", link).entries
    assert (entry.place, entry.row.link) == ("retired", link)
    assert writes == ["todos-retired.md"]


def test_pointing_a_row_at_its_own_file(thread, put, writes):
    link = todo_file(thread, put, "x\n")
    before = find_label(thread, "T1")
    writes.clear()
    assert point_at(thread, "T1", "todos/./a.md").entries == (before,)
    assert before.row.link == link
    assert writes == []


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("todos/gone.md", "MISSING"),
        ("artifacts/x.md", "WRONG_FOLDER"),
        ("todos/other.md", "ALREADY_INDEXED"),
        ("../elsewhere.md", "OUTSIDE_THREAD"),
    ],
)
def test_a_point_that_is_refused(thread, put, refused, path, code):
    todo_file(thread, put, "x\n")
    put("artifacts/x.md", "x\n")
    add_todo(thread, "Other", link=put("todos/other.md", "x\n"))
    with refused(code):
        point_at(thread, "T1", path)


def test_removing_a_row(thread, folder, put, writes):
    todo_file(thread, put, "x\n")
    before = find_label(thread, "T1")
    writes.clear()
    done = remove_row(thread, "T1")
    assert done.entries == (before,)
    assert done.next_empty is False  # The backlog holds nothing to pick from.
    assert writes == ["todos-index.md", "README.md"]
    assert (folder / "todos/a.md").read_text() == "x\n"
    assert "| T1 |" not in (folder / "todos-index.md").read_text()
    assert "Old" not in (folder / "README.md").read_text()
    assert add_todo(thread, "Again", text="y\n").entries[0].row.label == "T1"


def test_removing_the_last_next_todo_is_reported(thread):
    add_todo(thread, "Soon", text="x\n", state="next")
    add_todo(thread, "Later", text="x\n")
    assert remove_row(thread, "T1").next_empty


@pytest.mark.parametrize("fails", ["artifacts-index.md", "artifacts-starred.md"])
def test_removing_a_label_from_every_index(thread, folder, put, fail_write, fails):
    """A star and then a retire that stopped partway leave three rows."""
    list_artifact(thread, put("artifacts/a.md", "x\n"), "Plan")
    fail_write("artifacts-index.md")
    with pytest.raises(OSError):
        star_artifact(thread, "A1", "when planning")
    fail_write("artifacts-starred.md")
    with pytest.raises(OSError):
        retire(thread, "A1", "stale")
    fail_write(fails)
    with pytest.raises(OSError):
        remove_row(thread, "A1")
    # The row that counts is the last to go.
    assert find_label(thread, "A1").place == "starred"
    assert len(remove_row(thread, "A1").entries) == 1
    for name in ("index", "starred", "retired"):
        assert "| A1 |" not in (folder / f"artifacts-{name}.md").read_text()


def test_removing_a_label_that_two_entries_share(thread, seed):
    seed("decisions-index.md", Row("D1", "One", "./decisions/a.md", state="locked"))
    seed("decisions-retired.md", Row("D1", "Two", "./decisions/b.md", state="withdrawn"))
    done = remove_row(thread, "D1")
    assert [(e.place, e.row.title) for e in done.entries] == [("live", "One"), ("retired", "Two")]


def test_removing_a_row_that_is_not_there(thread, refused):
    log_decision(thread, "Use mddb", "x", text="x\n")
    with refused("NO_SUCH_ENTRY"):
        remove_row(thread, "D9")


def damage_todos_heading(folder) -> None:
    readme = folder / "README.md"
    readme.write_text(readme.read_text().replace("## Todos", "## Tasks"))


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("todos/new.md", titled("title: New")),
        ("todos/a.md", titled("title: Old")),
        ("todos/a.md", "# No title\n"),
    ],
)
def test_nothing_to_copy_is_not_refused_for_a_damaged_readme(
    thread, folder, put, writes, path, text
):
    todo_file(thread, put, titled("title: Old"))
    put(path, text)
    damage_todos_heading(folder)
    writes.clear()
    assert copy_title(thread, path) == Changed()
    assert writes == []


@pytest.mark.parametrize(
    ("line", "problem"),
    [("title: New", "README_UNREADABLE"), ('title: "a|b"', "UNREPRESENTABLE")],
)
def test_a_damaged_readme_is_reported_after_a_write(
    thread, folder, put, writes, line, problem
):
    put(todo_file(thread, put, titled("title: Old")), titled(line))
    damage_todos_heading(folder)
    writes.clear()
    done = copy_title(thread, "todos/a.md")
    assert done.title_problem == problem
    assert [entry.row.title for entry in done.entries] == ["Old"]
    assert writes == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [(titled("title: New"), "INDEX_UNREADABLE"), ("# No title\n", "")],
)
def test_a_damaged_index_is_reported_after_a_write(
    thread, folder, put, writes, text, problem
):
    index = folder / "artifacts-retired.md"
    index.write_text(index.read_text() + "a stray line\n")
    link = put("artifacts/new.md", text)
    writes.clear()
    assert copy_title(thread, link) == Changed(title_problem=problem)
    assert writes == []


def listed(folder) -> str:
    return (folder / "README.md").read_text()


@pytest.mark.parametrize("operation", ["point", "copy"])
def test_a_repeated_call_finishes_the_readme(thread, folder, put, fail_write, operation):
    todo_file(thread, put, titled("title: Old"))
    if operation == "point":
        put("todos/b.md", "x\n")
        line = "- T1 [Old](./todos/b.md)"

        def call():
            return point_at(thread, "T1", "todos/b.md")

    else:
        put("todos/a.md", titled("title: New"))
        line = "- T1 [New](./todos/a.md)"

        def call():
            return copy_title(thread, "todos/a.md")

    fail_write("README.md")
    with pytest.raises(OSError):
        call()
    assert line not in listed(folder)
    call()
    assert line in listed(folder)


def test_repeating_a_removal_finishes_the_readme(
    thread, folder, put, writes, fail_write, refused
):
    todo_file(thread, put, "x\n")
    fail_write("README.md")
    with pytest.raises(OSError):
        remove_row(thread, "T1")
    assert "- T1 [Old]" in listed(folder)
    writes.clear()
    assert remove_row(thread, "T1") == Changed()
    assert writes == ["README.md"]
    assert "- T1 [Old]" not in listed(folder)
    with refused("NO_SUCH_ENTRY"):
        remove_row(thread, "T1")


@pytest.mark.parametrize("finish", ["retire", "bring back"])
def test_pointing_moves_every_copy_of_a_row(
    thread, folder, put, writes, fail_write, finish
):
    """A retire that stopped partway, and then a file moved outside the tools."""
    list_artifact(thread, put("artifacts/a.md", "x\n"), "Plan")
    fail_write("artifacts-index.md")
    with pytest.raises(OSError):
        retire(thread, "A1", "stale")
    (folder / "artifacts/a.md").rename(folder / "artifacts/b.md")
    writes.clear()
    point_at(thread, "A1", "artifacts/b.md")
    # The file that counts is written last.
    assert writes == ["artifacts-retired.md", "artifacts-index.md"]
    if finish == "retire":
        retire(thread, "A1", "stale")
    else:
        bring_back(thread, "A1")
    entry = find_label(thread, "A1")
    assert entry.row.link == "./artifacts/b.md"
    assert entry.place == ("retired" if finish == "retire" else "live")


def test_a_rename_that_meets_a_write_of_the_file(thread, folder, put, monkeypatch):
    todo_file(thread, put, titled("title: Old"))
    original = _Commands.frontmatter

    def written_after_the_read(docs, key, *args, **kwargs):
        found = original(docs, key, *args, **kwargs)
        put("todos/a.md", titled("title: Old") + "More.\n")
        return found

    monkeypatch.setattr(_Commands, "frontmatter", written_after_the_read)
    with pytest.raises(Refused) as info:
        rename(thread, "T1", "New")
    assert info.value.code == "STALE"
    assert find_label(thread, "T1").row.title == "Old"
    assert (folder / "todos/a.md").read_text() == titled("title: Old") + "More.\n"


def test_a_title_is_copied_to_a_row_that_is_being_starred(thread, put, monkeypatch):
    """A lookup that reads the indexes in turn must not let the row move meanwhile."""
    link = put("artifacts/a.md", titled("title: Old"))
    list_artifact(thread, link, "Old")
    put(link, titled("title: New"))
    star = threading.Thread(target=star_artifact, args=(thread, "A1", "when planning"))
    original = _Commands.read

    def starred_between_the_reads(docs, key, *args, **kwargs):
        # The starred file has been read by now, and the live one not yet.
        if key.endswith("artifacts-index.md") and star.ident is None:
            star.start()
            star.join(0.5)  # it can't finish while the lookup holds the live index
        return original(docs, key, *args, **kwargs)

    monkeypatch.setattr(_Commands, "read", starred_between_the_reads)
    done = copy_title(thread, link)
    star.join()
    assert [entry.row.title for entry in done.entries] == ["New"]
    entry = find_label(thread, "A1")
    assert (entry.place, entry.row.title) == ("starred", "New")


def test_repeating_a_point_that_stopped_partway_finishes_it(thread, folder, put, fail_write):
    list_artifact(thread, put("artifacts/a.md", "x\n"), "Plan")
    fail_write("artifacts-index.md")
    with pytest.raises(OSError):
        retire(thread, "A1", "stale")
    (folder / "artifacts/a.md").rename(folder / "artifacts/b.md")
    fail_write("artifacts-index.md")
    with pytest.raises(OSError):
        point_at(thread, "A1", "artifacts/b.md")
    [entry] = point_at(thread, "A1", "artifacts/b.md").entries
    assert entry.row.link == "./artifacts/b.md"
    for name in ("index", "retired"):
        assert "./artifacts/a.md" not in (folder / f"artifacts-{name}.md").read_text()


def test_pointing_at_the_file_of_another_entry_with_the_same_label(
    thread, put, seed, refused
):
    seed("decisions-index.md", Row("D1", "One", put("decisions/a.md", "x\n"), state="locked"))
    link = put("decisions/b.md", "x\n")
    seed("decisions-retired.md", Row("D1", "Two", link, state="withdrawn"))
    with refused("ALREADY_INDEXED"):
        point_at(thread, "D1", link)
