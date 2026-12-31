"""The link lines of a README header."""

import pytest
from ai_workspace.threads.v3.header import Link, parse_links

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
