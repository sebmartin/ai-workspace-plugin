"""Logging, replacing and changing decisions."""

from datetime import date

import pytest
from ai_workspace.threads.v3.decisions import (
    change_decision,
    log_decision,
    set_superseded_by,
)
from ai_workspace.threads.v3.table import Row, files_of, parse


def rows_of(folder, place="live"):
    file = next(file for file in files_of("decisions") if file.place == place)
    return list(parse(file, (folder / file.name).read_text()).rows)


def test_logging_a_decision(thread, folder, writes):
    done = log_decision(
        thread, "Use mddb", " It stores threads. ", text="x\n", added=date(2026, 12, 20)
    )
    name = f"{date.today():%Y%m%d}-use-mddb.md"
    [entry] = done.entries
    assert entry.row == Row(
        "D1",
        "Use mddb",
        f"./decisions/{name}",
        state="proposed",
        summary="It stores threads.",
        added="2026-12-20",
    )
    assert rows_of(folder) == [entry.row]
    assert (folder / "decisions" / name).read_text() == "x\n"
    assert writes == [f"decisions/{name}", "decisions-index.md"]


def test_replacing_a_decision(thread, folder, put, writes):
    old = put("decisions/old.md", "---\ntitle: Old\n---\nbody\n")
    bad = put("decisions/bad.md", "---\na: b: c\n---\n")
    log_decision(thread, "Old", path=old)
    log_decision(thread, "Bad", path=bad)
    writes.clear()
    done = log_decision(thread, "New rule", "We do it.", text="x\n", replaces=["D1", "D2"])
    name = f"{date.today():%Y%m%d}-new-rule.md"
    assert [(e.row.label, e.place, e.row.state) for e in done.entries] == [
        ("D3", "live", "proposed"),
        ("D1", "retired", "superseded"),
        ("D2", "retired", "superseded"),
    ]
    assert done.file_unchanged == (bad,)
    assert f'superseded_by: "[D3](./{name})"' in (folder / "decisions/old.md").read_text()
    assert (folder / "decisions/old.md").read_text().endswith("---\nbody\n")
    assert (folder / "decisions/bad.md").read_text() == "---\na: b: c\n---\n"
    assert [w for w in writes if w != "decisions/bad.md"] == [
        f"decisions/{name}",
        "decisions/old.md",
        "decisions-index.md",
        "decisions-retired.md",
        "decisions-index.md",
    ]
    assert [row.label for row in rows_of(folder)] == ["D3"]
    assert [row.label for row in rows_of(folder, "retired")] == ["D1", "D2"]


def test_the_link_is_relative_to_the_replaced_file(thread, folder, put):
    log_decision(thread, "Old", path=put("decisions/2025/old.md", "body\n"))
    log_decision(thread, "New", path="decisions/new (1).md", text="x", replaces=["D1", "D1"])
    text = (folder / "decisions/2025/old.md").read_text()
    assert 'superseded_by: "[D2](../new%20%281%29.md)"' in text
    assert [row.label for row in rows_of(folder, "retired")] == ["D1"]


@pytest.mark.parametrize("content", [None, b"\0\1"])
def test_a_replaced_file_that_is_gone_or_binary_is_named(thread, folder, put, content):
    link = put("decisions/old.md", "body\n")
    log_decision(thread, "Old", path=link)
    if content is None:
        (folder / link).unlink()
    else:
        put(link, content)
    done = log_decision(thread, "New", text="x", replaces=["D1"])
    assert done.file_unchanged == (link,)
    assert [row.label for row in rows_of(folder, "retired")] == ["D1"]


def test_removing_a_field_that_is_not_there(thread, put, folder, writes):
    link = put("decisions/a.md", "# A\n")
    with thread.changing("decisions-index.md") as docs:
        assert set_superseded_by(docs, thread.root, link, None)
    assert writes == []
    with thread.changing("decisions-index.md") as docs:
        assert set_superseded_by(docs, thread.root, link, "[D2](./b.md)")
        assert set_superseded_by(docs, thread.root, link, None)
        assert not set_superseded_by(docs, thread.root, "./decisions/none.md", None)
    assert "superseded_by" not in (folder / link).read_text()


def test_the_readme_is_left_alone(thread, writes):
    log_decision(thread, "A", text="x")
    log_decision(thread, "B", text="x", replaces=["D1"])
    change_decision(thread, "D2", state="locked")
    assert "README.md" not in writes


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"text": "x", "replaces": ["D9"]}, "NO_SUCH_ENTRY"),
        ({"text": "x", "replaces": ["D1", "D2"]}, "NO_SUCH_ENTRY"),
        ({"text": "x", "replaces": ["D3"]}, "NO_SUCH_ENTRY"),
        ({"text": "x", "summary": "a|b"}, "UNREPRESENTABLE"),
        ({"text": "x", "state": "superseded"}, "STATE_UNKNOWN"),
        ({"path": "https://x.org"}, "WRONG_FOLDER"),
        ({}, "LINK_REQUIRED"),
    ],
)
def test_a_refused_decision_changes_nothing(thread, seed, refused, arguments, code):
    seed("decisions-index.md", Row("D1", "A", "./decisions/a.md", state="locked"))
    seed("decisions-retired.md", Row("D2", "B", "./decisions/b.md", state="withdrawn"))
    with refused(code):
        log_decision(thread, "New", **arguments)


def test_two_entries_with_one_label_change_nothing(thread, seed, refused):
    seed("decisions-index.md", Row("D1", "A", "./decisions/a.md", state="locked"))
    seed("decisions-retired.md", Row("D1", "B", "./decisions/b.md", state="withdrawn"))
    with refused("LABEL_CONFLICT"):
        log_decision(thread, "New", text="x", replaces=["D1"])


def test_changing_a_decision(thread, folder, put, writes):
    text = b"---\r\nstate: x\r\n---\r\n# A\r\n"
    log_decision(thread, "A", "Old.", path=put("decisions/a.md", text))
    writes.clear()
    done = change_decision(thread, "D1", state="locked")
    assert (done.entries[0].row.state, done.entries[0].row.summary) == ("locked", "Old.")
    done = change_decision(thread, "D1", summary="New.")
    assert (done.entries[0].row.state, done.entries[0].row.summary) == ("locked", "New.")
    assert rows_of(folder) == [done.entries[0].row]
    assert writes == ["decisions-index.md"] * 2
    assert (folder / "decisions/a.md").read_bytes() == text


@pytest.mark.parametrize(
    ("label", "arguments", "code"),
    [
        ("D1", {"state": "superseded"}, "STATE_UNKNOWN"),
        ("D1", {"summary": "a|b"}, "UNREPRESENTABLE"),
        ("D2", {"state": "locked"}, "NO_SUCH_ENTRY"),
        ("D9", {"state": "locked"}, "NO_SUCH_ENTRY"),
    ],
)
def test_a_refused_change_changes_nothing(thread, seed, refused, label, arguments, code):
    seed("decisions-index.md", Row("D1", "A", "./decisions/a.md", state="locked"))
    seed("decisions-retired.md", Row("D2", "B", "./decisions/b.md", state="withdrawn"))
    with refused(code) as info:
        change_decision(thread, label, **arguments)
    if code == "STATE_UNKNOWN":
        assert info.value.details == {
            "state": "superseded",
            "allowed": ("proposed", "partially-locked", "locked"),
        }


def test_a_replaced_decision_keeps_the_cells_of_added_columns(thread, folder, seed):
    (folder / "decisions-index.md").write_text(
        "| # | State | Decision | Summary | Added | Owner | Due |\n"
        "|---|---|---|---|---|---|---|\n"
        "| D1 | locked | [A](./decisions/a.md) | | 2026-12-01 | Seb | |\n"
    )
    seed("decisions-retired.md", Row("D2", "B", "./decisions/b.md", state="withdrawn"))
    log_decision(thread, "New", text="x", replaces=["D1"])
    retired = (folder / "decisions-retired.md").read_text()
    # An empty cell has nothing to lose, so `Due` is not added.
    assert retired.startswith("| # | State | Decision | Summary | Added | Owner |\n")
    assert [(row.label, row.extra) for row in rows_of(folder, "retired")] == [
        ("D2", {"Owner": ""}),
        ("D1", {"Owner": "Seb"}),
    ]
