"""The resume payload."""

from datetime import date, datetime

import pytest
from ai_workspace.threads.v3 import (
    add_todo,
    list_artifact,
    log_decision,
    resume,
    save_session,
    set_about,
    star_artifact,
)

BAD_BLOCK = "---\nsummary: a: b\n---\n"
NO_SUMMARY = "(frontmatter is not valid YAML, so no summary; worth fixing)"


@pytest.fixture
def rich_thread(thread, put):
    put("memory.md", "Always test.\n")
    put("artifacts/data.json", "{}")
    put("artifacts/guide.md", "guide")
    put("attachments/a.png", "a")
    day = date(2026, 1, 2)
    list_artifact(thread, "./artifacts/data.json", "Data", "The numbers", added=day)
    list_artifact(thread, "./artifacts/guide.md", "Guide", "How we write", added=day)
    star_artifact(thread, "A2", "writing docs")
    add_todo(thread, "Fix it", text="x", link="./todos/fix.md", state="started")
    add_todo(thread, "Later", text="x")
    log_decision(
        thread, "Rule", "We do it.", text="y", path="./decisions/rule.md", state="locked"
    )
    set_about(thread, "A thread about tests.")
    save_session(
        thread,
        slug="login",
        title="Login",
        summary="s",
        keywords="k",
        body="one",
        recently=["did"],
        up_next=[],
        readme_version=thread.storage.read(thread.key("README.md")).version,
        now=datetime(2026, 12, 31, 23, 52),
    )
    return thread


def session(put, name: str, body: str = "b", summary: str = "s", title: str = "") -> None:
    fields = f'summary: "{summary}"\n' + (f'title: "{title}"\n' if title else "")
    put(f"sessions/{name}", f"---\n{fields}---\n\n{body}\n")


HEADINGS = [
    "## Thread memory",
    "## Starred artifacts (1)",
    "**Started**: 2026-01-01",
    "## About",
    "## Status",
    "## Todos (1 started, 0 next, 1 backlog, 0 parked)",
    "## Decisions in force (1)",
    "## Artifacts (1)",
    "## Recent sessions (1 in full, 0 summarized, of 1)",
    "## Attachments (1)",
]


def test_the_parts_come_in_today_s_order(rich_thread):
    text = resume(rich_thread)
    places = [text.index(h) for h in HEADINGS]
    assert places == sorted(places)
    for line in (
        "- A2 [Guide](./artifacts/guide.md) -- How we write. Read when: writing docs.",
        "- T1 started [Fix it](./todos/fix.md)",
        "- D1 locked [Rule](./decisions/rule.md)\n  We do it.",
        "- A1 [Data](./artifacts/data.json) -- The numbers",
        "- [Login](./sessions/20261231-2352-login.md)\n\none",
        "Next is empty while the backlog holds 1.",
    ):
        assert line in text
    assert text.endswith("## Attachments (1)\n\na.png\n")
    assert "## Thread size" not in text and "memory.md is about" not in text


def test_no_decision_file_is_opened(rich_thread, folder):
    before = resume(rich_thread)
    (folder / "decisions" / "rule.md").unlink()
    assert resume(rich_thread) == before


def test_a_new_thread(thread):
    text = resume(thread)
    assert text.startswith("**Started**: 2026-01-01\n")
    assert "## Todos (0 started, 0 next, 0 backlog, 0 parked)\n\n- None\n" in text
    assert "## Recent sessions (0 in full, 0 summarized, of 0)" in text
    for absent in ("Thread memory", "Starred", "Attachments", "Next is empty"):
        assert absent not in text


@pytest.mark.parametrize("index", ["not a table\n", None])
def test_unparseable_files_and_the_sessions_index_do_not_stop_it(
    rich_thread, folder, put, index
):
    put("decisions/rule.md", BAD_BLOCK)
    put("sessions/20260101-0900-old.md", BAD_BLOCK + "old body\n")
    if index is None:
        (folder / "sessions-index.md").unlink()
    else:
        put("sessions-index.md", index)
    text = resume(rich_thread)
    assert "- [20260101-0900-old](./sessions/20260101-0900-old.md)\n\nold body\n" in text

    put("sessions/20261231-2359-big.md", "x" * 20_000)
    text = resume(rich_thread)
    assert f"- [20260101-0900-old](./sessions/20260101-0900-old.md)\n  {NO_SUMMARY}\n" in text
    assert "old body" not in text


def test_sessions_are_in_the_order_of_their_names(thread, put):
    names = [
        "notes.md",
        "2026-01-05-b.md",
        "20260105-0900-a.md",
        "20260105-1000-c.md",
        "20260106-d.md",
    ]
    for name in reversed(names):
        session(put, name, body=f"body of {name}")
    text = resume(thread)
    places = [text.index(f"(./sessions/{name})") for name in names]
    assert places == sorted(places)
    assert text.endswith("(./sessions/20260106-d.md)\n\nbody of 20260106-d.md\n")

    session(put, "20260106-d.md", body="x" * 20_000)
    assert resume(thread).endswith("x" * 20_000 + "\n")


def test_a_date_or_time_that_is_not_real_is_not_one(thread, put):
    names = ["20261399-z.md", "20260105-9999-z.md", "20260105-0001-a.md"]
    for name in names:
        session(put, name)
    text = resume(thread)
    places = [text.index(f"(./sessions/{name})") for name in names]
    assert places == sorted(places)


def test_bodies_fill_the_budget(thread, put):
    for day in range(1, 8):
        session(put, f"202601{day:02}-s.md", summary=f"summary {day}", title=f"S{day}")
    session(put, "20260108-big.md", body="z" * 20_000, summary="big", title="Big")
    text = resume(thread)
    assert "## Recent sessions (1 in full, 5 summarized, of 8)" in text
    for day in range(3, 8):
        assert f"- [S{day}](./sessions/202601{day:02}-s.md)\n  summary {day}\n" in text
    assert "[S2]" not in text and "  big\n" not in text
    assert text.endswith("- [Big](./sessions/20260108-big.md)\n\n" + "z" * 20_000 + "\n")


def test_older_bodies_are_in_full_while_they_fit(thread, put):
    session(put, "20260101-small.md", body="small")
    session(put, "20260102-large.md", body="L" * 13_000)
    session(put, "20260103-mid.md", body="M" * 2_000)
    text = resume(thread)
    # The large one does not fit, and the small one is not pulled past it.
    assert "## Recent sessions (1 in full, 2 summarized, of 3)" in text

    session(put, "20260104-new.md", body="new")
    assert "## Recent sessions (2 in full, 2 summarized, of 4)" in resume(thread)


def test_a_heading_in_a_body_goes_two_levels_down(thread, put):
    body = "## Todos\n##### Deep\n```\n## in a fence\n```\n# Top"
    session(put, "20260101-s.md", body=body)
    assert "#### Todos\n###### Deep\n```\n## in a fence\n```\n### Top\n" in resume(thread)


def test_many_attachments_are_counted_and_not_named(thread, put):
    for n in range(12):
        put(f"attachments/f{n:02}", "a")
    put("attachments/folder/one", "a")
    put("attachments/folder/two", "a")
    text = resume(thread)
    assert "## Attachments (13)\n\nNot indexed. List `attachments/` when you need one." in text
    assert "f00" not in text


def test_the_memory_and_size_notices(thread, put):
    put("memory.md", "m" * 14_001)
    text = resume(thread)
    assert "memory.md is about ~4,000 tokens and loads on every resume." in text
    assert "## Thread size" not in text
    put("memory.md", "m" * 60_000)
    assert resume(thread).startswith("## Thread size\n\n~17,000 tokens per resume.")


def test_memory_that_is_not_text_is_said_to_be_left_out(thread, put):
    put("memory.md", b"caf\xe9")
    assert "## Thread memory\n\nmemory.md is not text, so it isn't shown.\n" in resume(thread)


def test_next_holding_more_than_five(thread):
    for n in range(6):
        add_todo(thread, f"t{n}", text="x", state="next")
    assert "Next holds 6, more than five." in resume(thread)


def test_a_damaged_todos_index(thread, folder, refused):
    (folder / "todos-index.md").write_text("not a table\n")
    with refused("INDEX_UNREADABLE"):
        resume(thread)


def test_a_missing_readme(thread, folder, refused):
    (folder / "README.md").unlink()
    with refused("NO_SUCH_THREAD"):
        resume(thread)


def test_it_writes_nothing(rich_thread, writes):
    resume(rich_thread)
    assert writes == []


def test_a_session_that_is_not_text_is_said_to_be_left_out(thread, put):
    note = "(not text, so it isn't shown; worth fixing)"
    line = "- [20260101-s](./sessions/20260101-s.md)"
    put("sessions/20260101-s.md", b"---\nsummary: s\n---\n\ncaf\xe9\n")
    assert resume(thread).endswith(f"{line}\n\n{note}\n")

    session(put, "20260102-big.md", body="x" * 20_000)
    assert f"{line}\n  {note}\n" in resume(thread)
