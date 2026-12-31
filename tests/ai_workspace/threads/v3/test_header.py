"""The link lines of a README header."""

import pytest
from ai_workspace.threads.v3.header import (
    Link,
    add_link,
    parent_text,
    parse_links,
    remove_link,
)

H = "# t\n\n**Started**: 2026-01-01\n{lines}\n\n## About\n\nx\n"


def test_comma_separated_links():
    line = "**Related Threads**: [a](../a/README.md), [b](../b/README.md)"
    assert [x.name for x in parse_links(H.format(lines=line))] == ["a", "b"]


def test_middot_and_display_names():
    line = "**Child Threads**: [Some Name](../some-name/README.md) · [x](../x/README.md)"
    links = parse_links(H.format(lines=line))
    assert [(x.role, x.name, x.text) for x in links] == [
        ("Child", "some-name", "Some Name"),
        ("Child", "x", "x"),
    ]


@pytest.mark.parametrize("dash", ["\u2014", "\u2013", "-"])
def test_a_note_after_a_dash_keeps_its_commas(dash):
    line = (
        f"**Related Threads**: [some-topic](../some-topic/README.md) {dash} "
        "the thread this tool came out of, and more, [b](../b/README.md)"
    )
    a, b = parse_links(H.format(lines=line))
    assert a.note == "the thread this tool came out of, and more"
    assert (b.name, b.note) == ("b", "")


@pytest.mark.parametrize("dash", ["\u2014", "\u2013"])
def test_an_unspaced_em_or_en_dash_starts_a_note(dash):
    line = f"**Related Threads**: [a](../a/README.md){dash}the thread this came out of, and more"
    assert parse_links(H.format(lines=line)) == [
        Link("Related", "a", "a", "the thread this came out of, and more"),
    ]


def test_a_double_hyphen_starts_a_note():
    line = "**Related Threads**: [b](../b/README.md) -- the origin, a note"
    assert parse_links(H.format(lines=line)) == [
        Link("Related", "b", "b", "the origin, a note")
    ]


def test_text_after_a_separator_is_an_unresolved_name():
    line = "**Related Threads**: [a](../a/README.md), bare-name · other"
    assert parse_links(H.format(lines=line)) == [
        Link("Related", "a", "a", ""),
        Link("Related", None, "bare-name", ""),
        Link("Related", None, "other", ""),
    ]


def test_a_link_that_does_not_name_a_thread_readme_is_kept_as_written():
    line = "**Related Threads**: [x](../x/), [docs](https://e.org/a)"
    assert parse_links(H.format(lines=line)) == [
        Link("Related", None, "[x](../x/)", ""),
        Link("Related", None, "[docs](https://e.org/a)", ""),
    ]


@pytest.mark.parametrize("value", ["None", "", "none"])
def test_none_or_empty_is_no_links(value):
    assert parse_links(H.format(lines=f"**Parent Thread**: {value}")) == []


def test_roles_in_header_order_and_only_in_the_header():
    lines = "**Parent Thread**: [p](../p/README.md)\n**Child Threads**: [c](../c/README.md)"
    text = H.format(lines=lines) + "\n**Related Threads**: [late](../late/README.md)\n"
    assert [(x.role, x.name) for x in parse_links(text)] == [("Parent", "p"), ("Child", "c")]


def test_crlf_header_parses():
    text = "**Related Threads**: [a](../a/README.md) \u2014 why\r\n\r\n## About\r\n"
    assert parse_links(text)[0].note == "why"


def test_an_encoded_name_is_decoded():
    line = "**Related Threads**: [Q3](../Q3%20planning/README.md)"
    assert parse_links(H.format(lines=line)) == [Link("Related", "Q3 planning", "Q3", "")]


@pytest.mark.parametrize("target", ["..", "%2E%2E", "a%2Fb"])
def test_a_link_that_leads_elsewhere_is_no_thread(target):
    line = f"**Related Threads**: [x](../{target}/README.md)"
    assert [x.name for x in parse_links(H.format(lines=line))] == [None]


A, B = "[a](../a/README.md)", "[b](../b/README.md)"


def child(value):
    return f"# T\n\n**Started**: x\n**Child Threads**: {value}\n\n## Status\n"


def parent(value):
    return f"# T\n\n**Parent Thread**: {value}\n\n## Status\n"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (A, "None"),
        (f"{A}, {B}", B),
        (f"{B}, {A}", B),
        (f"{A} - split off, {B} - the rest", f"{B} - the rest"),
        (f"an old one, {A}", "an old one"),
        (f"{A} \u00b7 {B}", B),
        (f"{B} \u00b7 {A}", B),
        (f"{B}, {A} - split off, later", f"{B}, later"),
        (f"{B}, {A},", B),
        (f"{A} {B}", B),
    ],
)
def test_removing_a_link_keeps_the_others(before, after):
    assert remove_link(child(before), "Child", "a") == child(after)


@pytest.mark.parametrize("value", [B, "None", "some text"])
def test_removing_a_link_that_is_not_there_changes_nothing(value):
    assert remove_link(child(value), "Child", "a") == child(value)


@pytest.mark.parametrize("value", [A, "plain text", f"{B} - why, more"])
@pytest.mark.parametrize("name", ["a", None])
def test_removing_the_parent_clears_the_line(value, name):
    assert remove_link(parent(value), "Parent", name) == parent("None")


@pytest.mark.parametrize(
    ("value", "text"),
    [("None", ""), ("none", ""), ("", ""), (A, A), ("the old plan", "the old plan")],
)
def test_the_text_of_the_parent_line(value, text):
    assert parent_text(parent(value)) == text


def test_a_missing_parent_line_has_no_text():
    assert parent_text(child(A)) == ""


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("None", A),
        ("", A),
        (B, f"{B}, {A}"),
        ("an old one", f"an old one, {A}"),
        (A, A),
        (f"{B}, {A} - why", f"{B}, {A} - why"),
    ],
)
def test_adding_a_link(before, after):
    assert add_link(child(before), "Child", "a") == child(after)


def test_a_missing_line_is_added_after_the_last_key_line():
    text = "# T\n\n**Started**: x\n**Status**: Active\n\n## Status\n\n**Recently**: y\n"
    assert add_link(text, "Related", "a") == text.replace(
        "Active\n", f"Active\n**Related Threads**: {A}\n"
    )


def test_a_line_is_added_to_a_header_that_has_no_key_line():
    text = "# T\n\n## Status\n"
    added = add_link(text, "Parent", "a")
    assert added == f"# T\n\n**Parent Thread**: {A}\n\n## Status\n"
    assert parse_links(added) == [Link("Parent", "a", "a", "")]


def test_a_name_that_is_not_kebab_case_is_encoded_in_the_link():
    added = add_link(child("None"), "Child", "Q3 planning")
    assert added == child("[Q3 planning](../Q3%20planning/README.md)")
    assert parse_links(added) == [Link("Child", "Q3 planning", "Q3 planning", "")]
    assert remove_link(added, "Child", "Q3 planning") == child("None")


@pytest.mark.parametrize(
    ("name", "written"),
    [
        ("notes [old]", r"[notes \[old\]](../notes%20[old]/README.md)"),
        ("a]b", r"[a\]b](../a]b/README.md)"),
        ("a[b", r"[a\[b](../a[b/README.md)"),
        ("a\u00a0b", "[a\u00a0b](../a\u00a0b/README.md)"),
        ("a\u3000b", "[a\u3000b](../a\u3000b/README.md)"),
    ],
)
def test_a_link_to_an_unusual_name_reads_back(name, written):
    added = add_link(child(B), "Child", name)
    assert added == child(f"{B}, {written}")
    assert parse_links(added)[1] == Link("Child", name, name, "")
    assert add_link(added, "Child", name) == added
    assert remove_link(added, "Child", name) == child(B)


def test_two_spaces_at_the_end_of_a_line_are_kept():
    assert add_link(child(f"{B}  "), "Child", "a") == child(f"{B}, {A}  ")


def test_a_line_in_a_code_block_is_not_a_link_line():
    fenced = "```\n**Child Threads**: None\n```\n"
    text = f"# T\n\n{fenced}**Child Threads**: {B}\n\n## Status\n"
    assert add_link(text, "Child", "a") == text.replace(B, f"{B}, {A}")
