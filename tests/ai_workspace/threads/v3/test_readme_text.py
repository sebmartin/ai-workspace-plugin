"""The sections of a README, as text to text."""

from datetime import date

import pytest
from ai_workspace.threads.v3.readme import (
    check_status,
    check_todos,
    checked_about,
    checked_items,
    section,
    with_about,
    with_last_session,
    with_status,
    with_todos,
)
from ai_workspace.threads.v3.refusal import ThreadRefused
from ai_workspace.threads.v3.table import Row

README = (
    "# Thread: t\n\n**Started**: 2026-01-01\n**Status**: Active\n**Last Session**: 2026-01-01\n"
    "**Parent Thread**: None\n**Child Threads**: None\n**Related Threads**: None\n\n"
    "## Status\n\nold\n\n## Todos\n\n- None\n\n## Mine\n\nkept  \n\n\n## About\n\nold\n\n"
    "---\n\n**Indexes**: x\n"
)


def refusal(call):
    with pytest.raises(ThreadRefused) as info:
        call()
    return info.value.code, info.value.details


def test_todos_lists_started_and_next_and_counts_the_rest():
    rows = [Row("T41", "Design [it]", "./todos/a b.md", state="started"),
            *[Row(f"T{n}", "x", "./todos/x.md", state="backlog") for n in range(13)],
            Row("T40", "y", "./todos/y.md", state="parked")]
    assert section(with_todos(README, rows), "Todos") == (
        "**Started**\n- T41 [Design [it]](./todos/a%20b.md)\n\n**Next**\n- None\n\n"
        "13 backlog, 1 parked in [todos](./todos-index.md).")


def test_the_last_line_goes_when_nothing_is_counted():
    assert section(with_todos(README, []), "Todos") == "**Started**\n- None\n\n**Next**\n- None"


@pytest.mark.parametrize(("change", "start", "end"), [
    (lambda t: with_todos(t, []), "## Todos", "## Mine"),
    (lambda t: with_status(t, ["a"], []), "## Status", "## Todos"),
    (lambda t: with_about(t, "new"), "## About", "---\n\n**Indexes**"),
])
def test_the_rest_of_the_readme_stays(change, start, end):
    after = change(README)
    assert after != README
    assert after[: after.index(start)] == README[: README.index(start)]
    assert after[after.index(end):] == README[README.index(end):]
    assert change(after) == after


def test_a_section_at_the_end_of_the_text():
    text = "# Thread: t\n\n## About\n\nold"
    assert with_about(text, "new") == "# Thread: t\n\n## About\n\nnew\n"


def test_status_has_two_lists():
    assert section(with_status(README, ["did \\1 in C:\\new"], []), "Status") == (
        "**Recently**\n- did \\1 in C:\\new\n\n**Up next**\n- None")


@pytest.mark.parametrize("name", ["Status", "About"])
def test_a_missing_section_goes_above_the_indexes(name):
    bare = "# Thread: t\n\n## Todos\n\n- None\n\n---\n\n**Indexes**: x\n"
    after = with_status(bare, ["a"], []) if name == "Status" else with_about(bare, "a")
    assert f"## {name}\n\n" in after and after.endswith("\n\n---\n\n**Indexes**: x\n")


@pytest.mark.parametrize("bare", ["# Thread: t", "# Thread: t\n", "# Thread: t\n\n"])
def test_a_missing_section_without_indexes_goes_at_the_end(bare):
    assert with_about(bare, "a") == "# Thread: t\n\n## About\n\na\n"


def test_a_section_that_is_not_there_is_empty():
    assert section("# Thread: t\n", "About") == ""


@pytest.mark.parametrize(("text", "count"), [
    ("# Thread: t\n", 0),
    ("## Todos\n\n- None\n\n## Todos\n\n- None\n", 2),
])
def test_todos_needs_exactly_one_heading(text, count):
    expected = ("README_UNREADABLE", {"heading": "Todos", "count": count})
    assert refusal(lambda: check_todos(text)) == expected
    assert refusal(lambda: with_todos(text, [])) == expected


def test_status_and_about_cannot_be_there_twice():
    twice = "## Status\n\na\n\n## Status\n\nb\n\n## About\n\nc\n\n## About\n\nd\n"
    status = ("README_UNREADABLE", {"heading": "Status", "count": 2})
    assert refusal(lambda: check_status(twice)) == status
    assert refusal(lambda: with_status(twice, ["a"], [])) == status
    assert refusal(lambda: with_about(twice, "e")) == (
        "README_UNREADABLE", {"heading": "About", "count": 2})
    check_status("# Thread: t\n")


def test_last_session_changes_only_its_line():
    assert with_last_session(README, date(2026, 2, 3)) == README.replace(
        "**Last Session**: 2026-01-01", "**Last Session**: 2026-02-03")


def test_a_missing_last_session_goes_under_started():
    bare = README.replace("**Last Session**: 2026-01-01\n", "")
    assert with_last_session(bare, date(2026, 2, 3)) == bare.replace(
        "**Started**: 2026-01-01\n", "**Started**: 2026-01-01\n**Last Session**: 2026-02-03\n")


def test_a_last_session_line_in_a_section_is_left_alone():
    text = "**Started**: 2026-01-01\n\n## Mine\n\n**Last Session**: quoted\n"
    assert with_last_session(text, date(2026, 2, 3)) == (
        "**Started**: 2026-01-01\n**Last Session**: 2026-02-03\n\n"
        "## Mine\n\n**Last Session**: quoted\n")


def test_an_about_is_stripped():
    assert checked_about("\n  What it is. \n") == "What it is."
    assert checked_about("word " * 50) == ("word " * 50).strip()


@pytest.mark.parametrize(("about", "code", "details"), [
    (" \n ", "ABOUT_EMPTY", {}),
    ("word " * 51, "ABOUT_TOO_LONG", {"limit": 50, "words": 51}),
    ("a\n# b", "ABOUT_UNREPRESENTABLE", {"line": "# b"}),
    ("a\n###### b", "ABOUT_UNREPRESENTABLE", {"line": "###### b"}),
    ("a\n---", "ABOUT_UNREPRESENTABLE", {"line": "---"}),
])
def test_an_about_that_is_refused(about, code, details):
    assert refusal(lambda: checked_about(about)) == (code, details)


def test_status_items_are_stripped():
    assert checked_items([" a \n"], []) == (["a"], [])


@pytest.mark.parametrize(("recently", "up_next", "code", "details"), [
    ([], ["a"], "RECENTLY_EMPTY", {}),
    (["a"] * 4, [], "TOO_MANY_ITEMS", {"field": "recently", "limit": 3}),
    (["a"], ["b"] * 4, "TOO_MANY_ITEMS", {"field": "up_next", "limit": 3}),
    (["a"], [" "], "ITEM_EMPTY", {"field": "up_next"}),
    (["a\u2028b"], [], "ITEM_HAS_LINE_BREAK", {"field": "recently"}),
])
def test_status_items_that_are_refused(recently, up_next, code, details):
    assert refusal(lambda: checked_items(recently, up_next)) == (code, details)


# A hand-written section quoting a README, with headings and a rule in a fence.
FENCED = (
    "## Mine\n\n{fence}markdown\n## Status\n## Todos\n## About\n---\n\n**Indexes**: y\n"
    "{fence}\nmy notes\n\n"
)


@pytest.mark.parametrize("fence", ["```", "~~~~", "  ```"])
@pytest.mark.parametrize("change", [
    lambda t: with_todos(t, []),
    lambda t: with_status(t, ["a"], []),
    lambda t: with_about(t, "new"),
])
def test_headings_in_a_fence_are_not_sections(fence, change):
    mine = FENCED.format(fence=fence)
    text = README.replace("## Mine\n\nkept  \n\n\n", mine)
    after = change(text)
    assert after != text
    assert mine in after
    assert change(after) == after


def test_a_missing_section_is_not_added_inside_a_fence():
    text = "# Thread: t\n\n" + FENCED.format(fence="```")
    assert with_about(text, "a") == text + "## About\n\na\n"
    assert section(text, "Status") == ""


def test_a_fence_in_a_section_is_replaced_with_it():
    text = "## Status\n\n```\n## quoted\n---\n```\n\n## Mine\n\nkept\n"
    assert with_status(text, ["a"], []) == (
        "## Status\n\n**Recently**\n- a\n\n**Up next**\n- None\n\n## Mine\n\nkept\n")


def test_a_fence_that_is_never_closed_hides_nothing():
    text = "## Mine\n\n```\nstray\n\n## About\n\nold\n"
    assert with_about(text, "new") == "## Mine\n\n```\nstray\n\n## About\n\nnew\n"


def test_an_about_may_hold_a_closed_fence():
    assert checked_about("Run:\n```\nmake\n```") == "Run:\n```\nmake\n```"


@pytest.mark.parametrize("line", ["```", "~~~ sh"])
def test_an_about_cannot_leave_a_fence_open(line):
    assert refusal(lambda: checked_about(f"a\n{line}\nb")) == (
        "ABOUT_UNREPRESENTABLE", {"line": line})
