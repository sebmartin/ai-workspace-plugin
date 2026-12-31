"""Retiring entries and bringing them back."""

from dataclasses import replace

import pytest
from ai_workspace.threads.v3 import (
    Code,
    ThreadRefused,
    add_todo,
    bring_back,
    find_label,
    list_artifact,
    log_decision,
    retire,
    star_artifact,
)
from ai_workspace.threads.v3.table import LIVE_STATES, RETIRED_STATES, Row, files_of, parse


def rows_in(folder, name):
    kind = name.split("-")[0]
    file = next(file for file in files_of(kind) if file.name == name)
    return list(parse(file, (folder / name).read_text()).rows)


def labels_in(folder, name):
    return [row.label for row in rows_in(folder, name)]


@pytest.fixture
def full_thread(thread, put):
    """A thread holding T1 in `next`, D1 and A1."""
    add_todo(thread, "Write the parser", text="x\n", state="next")
    log_decision(thread, "Use mddb", "It stores threads.", text="x\n")
    list_artifact(thread, put("artifacts/plan.md", "x\n"), "The plan", "Next steps.")
    return thread


@pytest.mark.parametrize(
    ("label", "gone", "back"),
    [("T1", "done", "next"), ("D1", "withdrawn", "locked"), ("A1", "stale", "")],
)
def test_an_entry_comes_back_with_its_label(full_thread, label, gone, back):
    before = find_label(full_thread, label).row
    [retired] = retire(full_thread, label, gone).entries
    assert (retired.place, retired.row) == ("retired", replace(before, state=gone))
    assert find_label(full_thread, label) == retired
    [entry] = bring_back(full_thread, label, back).entries
    assert (entry.place, entry.row) == ("live", replace(before, state=back))
    assert find_label(full_thread, label) == entry


@pytest.mark.parametrize(
    ("label", "gone", "back", "name", "readme"),
    [
        ("T1", "done", "next", "todos", ["README.md"]),
        ("D1", "withdrawn", "locked", "decisions", []),
        ("A1", "stale", "", "artifacts", []),
    ],
)
def test_what_a_retire_and_a_return_write(
    full_thread, writes, label, gone, back, name, readme
):
    retire(full_thread, label, gone)
    assert writes == [f"{name}-retired.md", f"{name}-index.md", *readme]
    writes.clear()
    bring_back(full_thread, label, back)
    assert writes == [f"{name}-index.md", f"{name}-retired.md", *readme]


def test_a_retired_label_is_not_used_again(full_thread):
    retire(full_thread, "T1", "dropped")
    assert add_todo(full_thread, "Another", text="y\n").entries[0].row.label == "T2"


def test_a_retire_that_stopped_partway_is_finished(full_thread, folder, fail_write):
    fail_write("todos-index.md")
    with pytest.raises(OSError):
        retire(full_thread, "T1", "done")
    assert all("| T1 |" in (folder / f"todos-{n}.md").read_text() for n in ("index", "retired"))
    assert find_label(full_thread, "T1").place == "live"
    retire(full_thread, "T1", "done")
    assert "| T1 |" not in (folder / "todos-index.md").read_text()
    assert (folder / "todos-retired.md").read_text().count("| T1 |") == 1


@pytest.mark.parametrize("starred_and_live", [False, True])
def test_retiring_a_starred_artifact(full_thread, folder, writes, fail_write, starred_and_live):
    if starred_and_live:
        fail_write("artifacts-index.md")
        with pytest.raises(OSError):
            star_artifact(full_thread, "A1", "when planning")
    else:
        star_artifact(full_thread, "A1", "when planning")
    writes.clear()
    done = retire(full_thread, "A1", "superseded")
    assert done.star_dropped == "when planning"
    assert done.entries[0].row.read_when == ""
    live = ["artifacts-index.md"] if starred_and_live else []
    assert writes == ["artifacts-retired.md", "artifacts-starred.md", *live]
    assert labels_in(folder, "artifacts-starred.md") == []
    assert labels_in(folder, "artifacts-index.md") == []
    assert labels_in(folder, "artifacts-retired.md") == ["A1"]
    assert "when planning" not in (folder / "artifacts-retired.md").read_text()


def test_a_retired_row_beside_a_starred_one_is_brought_back_as_starred(
    full_thread, folder, fail_write
):
    star_artifact(full_thread, "A1", "when planning")
    fail_write("artifacts-starred.md")
    with pytest.raises(OSError):
        retire(full_thread, "A1", "stale")
    [entry] = bring_back(full_thread, "A1").entries
    assert (entry.place, entry.row.read_when) == ("starred", "when planning")
    assert labels_in(folder, "artifacts-starred.md") == ["A1"]
    assert labels_in(folder, "artifacts-index.md") == []
    assert labels_in(folder, "artifacts-retired.md") == []


def test_repeating_a_retire_brings_the_readme_up_to_date(full_thread, folder, fail_write):
    fail_write("README.md")
    with pytest.raises(OSError):
        retire(full_thread, "T1", "done")
    assert "Write the parser" in (folder / "README.md").read_text()
    retire(full_thread, "T1", "done")
    assert "Write the parser" not in (folder / "README.md").read_text()


@pytest.mark.parametrize(
    ("label", "gone", "other"),
    [("T1", "done", "dropped"), ("D1", "withdrawn", "superseded"), ("A1", "stale", "superseded")],
)
def test_retiring_again(full_thread, writes, refused, label, gone, other):
    first = retire(full_thread, label, gone)
    writes.clear()
    assert retire(full_thread, label, gone).entries == first.entries
    assert writes == []
    with refused("NO_SUCH_ENTRY") as info:
        retire(full_thread, label, other)
    assert info.value.details == {"label": label, "state": gone}


@pytest.mark.parametrize(
    ("label", "gone", "back", "name"),
    [
        ("T1", "done", "next", "todos"),
        ("D1", "withdrawn", "locked", "decisions"),
        ("A1", "stale", "", "artifacts"),
    ],
)
def test_a_bring_back_that_stopped_partway_is_finished(
    full_thread, folder, fail_write, label, gone, back, name
):
    retire(full_thread, label, gone)
    fail_write(f"{name}-retired.md")
    with pytest.raises(OSError):
        bring_back(full_thread, label, back)
    assert labels_in(folder, f"{name}-index.md") == [label]
    assert labels_in(folder, f"{name}-retired.md") == [label]
    [entry] = bring_back(full_thread, label, back).entries
    assert (entry.place, entry.row.state) == ("live", back)
    assert labels_in(folder, f"{name}-index.md") == [label]
    assert labels_in(folder, f"{name}-retired.md") == []


@pytest.mark.parametrize(("label", "state"), [("T1", "backlog"), ("D1", "proposed"), ("A1", "")])
def test_a_live_entry_is_not_brought_back(full_thread, refused, label, state):
    with refused("NOT_RETIRED") as info:
        bring_back(full_thread, label, state)
    assert info.value.details == {"label": label}


def test_bringing_back_a_todo_again_refreshes_the_readme(
    full_thread, folder, writes, fail_write
):
    retire(full_thread, "T1", "done")
    fail_write("README.md")
    with pytest.raises(OSError):
        bring_back(full_thread, "T1", "next")
    writes.clear()
    [entry] = bring_back(full_thread, "T1", "next").entries
    assert (entry.place, entry.row.state) == ("live", "next")
    assert writes == ["README.md"]
    assert "Write the parser" in (folder / "README.md").read_text()


@pytest.mark.parametrize(
    ("state", "order"),
    [("next", ["T2", "T3", "T1"]), ("backlog", ["T2", "T1", "T3"])],
)
def test_where_a_returning_todo_lands(full_thread, folder, state, order):
    add_todo(full_thread, "Second", text="x\n", state="next")
    add_todo(full_thread, "Third", text="x\n", state=state)
    retire(full_thread, "T1", "done")
    bring_back(full_thread, "T1", state)
    assert labels_in(folder, "todos-index.md") == order


def test_what_next_holds_is_reported(full_thread):
    add_todo(full_thread, "Later", text="x\n")
    assert retire(full_thread, "T1", "done").next_empty
    for number in range(5):
        add_todo(full_thread, f"Soon {number}", text="x\n", state="next")
    assert bring_back(full_thread, "T1", "next").next == 6


def test_a_replaced_decision_comes_back_without_superseded_by(full_thread, folder, writes):
    old = find_label(full_thread, "D1").row.link.removeprefix("./")
    log_decision(full_thread, "New rule", text="x\n", replaces=["D1"])
    writes.clear()
    done = bring_back(full_thread, "D1", "locked")
    assert done.file_unchanged == ()
    assert "superseded_by" not in (folder / old).read_text()
    assert writes == [old, "decisions-index.md", "decisions-retired.md"]


def test_a_decision_file_that_cannot_be_parsed_is_named(full_thread, folder):
    link = find_label(full_thread, "D1").row.link
    retire(full_thread, "D1", "withdrawn")
    (folder / link).write_text("---\na: b: c\n---\n")
    done = bring_back(full_thread, "D1", "locked")
    assert done.file_unchanged == (link,)
    assert done.entries[0].place == "live"
    assert (folder / link).read_text() == "---\na: b: c\n---\n"


def test_a_retired_row_with_another_link_is_a_conflict(full_thread, seed, refused):
    seed("todos-retired.md", Row("T1", "Other", "./todos/other.md", state="done"))
    with refused("LABEL_CONFLICT"):
        retire(full_thread, "T1", "done")
    with refused("LABEL_CONFLICT"):
        bring_back(full_thread, "T1", "next")


def test_a_starred_row_with_another_link_is_a_conflict(full_thread, seed, refused):
    seed("artifacts-starred.md", Row("A1", "Other", "./artifacts/other.md", read_when="x"))
    with refused("LABEL_CONFLICT"):
        retire(full_thread, "A1", "stale")


def test_a_session_cannot_be_retired(thread, refused):
    with refused("NOT_RETIRABLE") as info:
        retire(thread, "S1", "done")
    assert info.value.details == {"label": "S1"}
    with refused("NOT_RETIRABLE"):
        bring_back(thread, "S1")


@pytest.mark.parametrize(
    ("label", "kind"), [("T1", "todos"), ("D1", "decisions"), ("A1", "artifacts")]
)
@pytest.mark.parametrize("state", ["", "open"])
def test_an_unknown_state(full_thread, refused, label, kind, state):
    with refused("STATE_UNKNOWN") as info:
        retire(full_thread, label, state)
    assert info.value.details == {"state": state, "allowed": RETIRED_STATES[kind]}
    if kind == "artifacts" and not state:
        return  # An artifact has no live state, so none is given.
    retire(full_thread, label, RETIRED_STATES[kind][0])
    with refused("STATE_UNKNOWN") as info:
        bring_back(full_thread, label, state)
    assert info.value.details == {"state": state, "allowed": LIVE_STATES[kind]}


@pytest.mark.parametrize("label", ["T9", "nonsense"])
def test_a_label_that_names_nothing(full_thread, refused, label):
    with refused("NO_SUCH_ENTRY"):
        retire(full_thread, label, "done")
    with refused("NO_SUCH_ENTRY"):
        bring_back(full_thread, label, "next")


def test_a_retire_that_would_lose_an_added_cell_is_refused(full_thread, folder, writes):
    """An added column may have the name of one that the retired file needs."""
    index = folder / "artifacts-index.md"
    header, dashes, row = index.read_text().splitlines()
    index.write_text(f"{header} State |\n{dashes}---|\n{row} draft |\n")
    before = {path.name: path.read_text() for path in folder.glob("artifacts-*.md")}
    writes.clear()
    with pytest.raises(ThreadRefused) as refused:
        retire(full_thread, "A1", "stale")
    assert refused.value.code == Code.UNREPRESENTABLE
    assert refused.value.details["field"] == "State"
    assert writes == []
    assert {path.name: path.read_text() for path in folder.glob("artifacts-*.md")} == before
