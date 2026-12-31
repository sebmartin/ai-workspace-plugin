"""The index tables of schema 3, to and from text."""

import pytest
from ai_workspace.threads.v3.refusal import ThreadRefused
from ai_workspace.threads.v3.table import (
    INDEX_FILES,
    LIVE_STATES,
    PREFIXES,
    RETIRED_STATES,
    Row,
    Table,
    checked,
    decode_link,
    empty,
    encode_link,
    files_of,
    is_url,
    parse,
    render,
)

TODOS = files_of("todos")[0]
TEXT = (
    "| # | State | Todo | Added |\n"
    "|---|---|---|---|\n"
    "| T41 | started | [Design the disk format](./todos/20261223-disk-format.md) | 2026-12-23 |\n"
    "| T38 | next | [Fix the login page](https://github.com/example/app/issues/12) | 2026-12-20 |\n"
)


def bad_lines(file, text):
    with pytest.raises(ThreadRefused) as info:
        parse(file, text)
    assert info.value.code == "INDEX_UNREADABLE"
    assert info.value.details["file"] == file.name
    return [number for number, _ in info.value.details["lines"]]


def test_the_example_reads_and_writes_back():
    table = parse(TODOS, TEXT)
    assert [(r.label, r.state, r.title) for r in table.rows] == [
        ("T41", "started", "Design the disk format"), ("T38", "next", "Fix the login page")]
    assert render(TODOS, table) == TEXT


def test_the_eight_files_and_the_order_that_counts():
    assert [f.name for f in INDEX_FILES] == [
        "todos-index.md", "todos-retired.md", "decisions-index.md", "decisions-retired.md",
        "artifacts-starred.md", "artifacts-index.md", "artifacts-retired.md",
        "sessions-index.md"]
    assert [f.place for f in files_of("artifacts")] == ["starred", "live", "retired"]


@pytest.mark.parametrize("file", INDEX_FILES, ids=[f.name for f in INDEX_FILES])
def test_an_empty_file_is_its_header(file):
    text = empty(file)
    assert text.splitlines()[0] == "| " + " | ".join(file.columns) + " |"
    assert parse(file, text) == Table(file.columns, ())


@pytest.mark.parametrize("file", INDEX_FILES, ids=[f.name for f in INDEX_FILES])
@pytest.mark.parametrize("name", ["a b(1)|50%.md", "c#1?.md", "réunion.md", "a%20b.md"])
def test_every_file_reads_back_the_same(file, name):
    states = {"live": LIVE_STATES, "starred": LIVE_STATES, "retired": RETIRED_STATES}[file.place]
    row = Row(label=f"{PREFIXES[file.kind]}7", title="A [draft](x) of [it]",
              link=f"./{file.kind}/{name}",
              state=(states[file.kind] or ("",))[0],
              summary="s" if "Summary" in file.columns else "",
              description="d" if "Description" in file.columns else "",
              read_when="w" if "Read when" in file.columns else "", added="2026-12-31")
    table = Table(file.columns, (row,))
    assert parse(file, render(file, table)) == table


@pytest.mark.parametrize("end", ["\u00a0", "\u3000", "\x1f", " \u00a0", "\u00a0 "])
@pytest.mark.parametrize("file", INDEX_FILES, ids=[f.name for f in INDEX_FILES])
def test_a_name_ending_in_what_strip_removes_reads_back(file, end):
    states = {"live": LIVE_STATES, "starred": LIVE_STATES, "retired": RETIRED_STATES}[file.place]
    row = Row(label=f"{PREFIXES[file.kind]}7", title="T", link=f"./{file.kind}/Plan{end}",
              state=(states[file.kind] or ("",))[0])
    table = Table(file.columns, (row,))
    assert parse(file, render(file, table)) == table


@pytest.mark.parametrize("field", ["title", "summary", "description", "read_when", "link"])
def test_text_that_utf8_cannot_encode_is_refused(field):
    with pytest.raises(ThreadRefused) as info:
        checked(field, "a\ud800")
    assert info.value.code == "UNREPRESENTABLE" and info.value.details["field"] == field


def test_only_what_would_break_a_link_is_encoded():
    assert encode_link("./a b(1)|50%#?é.md") == "./a%20b%281%29%7C50%25%23%3Fé.md"
    assert encode_link("./a\tb\\c.md") == "./a%09b%5Cc.md"
    assert encode_link("https://x.org/a%20b (c)|d#e") == "https://x.org/a%20b%20%28c%29%7Cd#e"
    assert decode_link("https://x.org/a%20b") == "https://x.org/a%20b"


@pytest.mark.parametrize(("link", "url"), [
    ("http://x.org", True), ("HTTPS://x.org", True), ("./todos/a.md", False),
    ("ftp://x.org", False),
])
def test_only_http_and_https_links_are_urls(link, url):
    assert is_url(link) is url


@pytest.mark.parametrize("value", ["a|b", "a\nb", "a\n", "a\u2028b", "a\x0bb"])
def test_text_that_breaks_a_cell_is_refused(value):
    with pytest.raises(ThreadRefused) as info:
        checked("summary", value)
    assert info.value.code == "UNREPRESENTABLE" and info.value.details["field"] == "summary"


def test_an_empty_title_is_refused():
    with pytest.raises(ThreadRefused) as info:
        checked("title", "  ")
    assert info.value.code == "UNREPRESENTABLE" and info.value.details["field"] == "title"


def test_other_text_is_stripped_and_kept():
    assert checked("summary", "") == ""
    assert checked("title", "  a  ") == "a"
    assert checked("link", "a|b") == "a|b"


def test_an_unknown_column_and_short_rows_survive():
    text = ("| # | State | Todo | Added | Due |\n|---|---|---|---|---|\n"
            "| T2 | next | [b](./todos/b.md) | 2026-12-20 | soon |\n"
            "| T1 | next | [a](./todos/a.md) |\n")
    table = parse(TODOS, text)
    assert table.rows[0].extra == {"Due": "soon"} and table.rows[1].added == ""
    assert render(TODOS, table).splitlines()[2:] == [
        "| T2 | next | [b](./todos/b.md) | 2026-12-20 | soon |",
        "| T1 | next | [a](./todos/a.md) |  |  |"]


def test_columns_are_found_by_name():
    text = ("| Added | Summary | Todo | State | # |\n|:--|---|---|---|--:|\n\n"
            "| 2026-12-20 | mine | [a](./todos/a.md) | next | T1 |\n\n")
    table = parse(TODOS, text)
    row = table.rows[0]
    assert (row.label, row.state, row.title, row.added) == ("T1", "next", "a", "2026-12-20")
    # Summary isn't a column of this file, so it is kept as an unknown one.
    assert row.summary == "" and row.extra == {"Summary": "mine"}
    assert render(TODOS, table).splitlines()[2] == (
        "| 2026-12-20 | mine | [a](./todos/a.md) | next | T1 |")


def test_an_extra_without_a_column_is_not_written():
    row = Row("T1", "a", "./todos/a.md", state="next", extra={"Due": "soon"})
    assert "soon" not in render(TODOS, Table(TODOS.columns, (row,)))


HEAD = "| # | State | Todo | Added |\n|---|---|---|---|\n"
GOOD = "| T1 | next | [a](./todos/a.md) | 2026-12-20 |\n"


@pytest.mark.parametrize(("text", "lines"), [
    (HEAD + "\nstray\n" + GOOD, [4]),
    (HEAD + GOOD + "| T2 | next | [b](./b) | x | y |\n", [4]),          # too many cells
    (HEAD + GOOD + GOOD, [3, 4]),                                       # a label twice
    (HEAD + "| D1 | next | [a](./todos/a.md) | x |\n", [3]),            # another kind's label
    (HEAD + "| T1 | done | [a](./todos/a.md) | x |\n", [3]),            # a retired state
    (HEAD + "| T1 | next | a | x |\n", [3]),                            # no link
    (HEAD + "| T1 | next | [a](todos/a.md) | x |\n", [3]),              # neither ./ nor a URL
    ("| # | State | Todo |\n|---|---|---|\n", [1]),                     # a column is missing
    ("| # | State | Todo | Added | Added |\n|---|---|---|---|---|\n", [1]),
    ("| # | State | Todo | Added |\n" + GOOD, [1]),                     # no line of dashes
    ("", []), (None, []),                                               # no header, not text
    ("# Todos\n" + HEAD + GOOD, [1]),                                   # text above the table
    (HEAD + "| T01 | next | [a](./todos/a.md) | x |\n", [3]),           # a leading zero
    (HEAD + "| T1 | next | [a](./todos/a.md) | x\n", [3]),              # no closing bar
    (HEAD + "stray\n" + GOOD + "also\n", [3, 5]),                       # every bad line
    # A decoded line break or a byte that isn't UTF-8 could not be written back.
    (HEAD + "| T1 | next | [a](./todos/a%0Ab.md) | x |\n", [3]),
    (HEAD + "| T1 | next | [a](./todos/a%FF.md) | x |\n", [3]),
    # Text the next write would encode into another destination.
    (HEAD + "| T1 | next | [a](./todos/a.md) (old) | x |\n", [3]),       # trailing text
    (HEAD + "| T1 | next | [a](./todos/a.md)(old) | x |\n", [3]),
    (HEAD + '| T1 | next | [a](./todos/a.md "tip") | x |\n', [3]),       # a tooltip
    (HEAD + '| T1 | next | [a](https://x.org "a tip") | x |\n', [3]),
    (HEAD + "| T1 | next | [a](https://x.org)(old) | x |\n", [3]),
    (HEAD + "| T1 | next | [a](./todos/a.md#part) | x |\n", [3]),        # a fragment
    (HEAD + "| T1 | next | [a](./todos/a.md?raw) | x |\n", [3]),
    (HEAD + "| T1 | next | [a](./todos/a.md 'tip') | x |\n", [3]),
    (HEAD + "| T1 | next | [a](./todos/a.md (tip)) | x |\n", [3]),
    (HEAD + "| T1 | next | [a](./todos/a.md ) | x |\n", [3]),            # a space at the end
    (HEAD + "| T1 | next | [a](./todos/a(.md) | x |\n", [3]),            # not in pairs
    (HEAD + "| T1 | next | [a](./todos/a\\_b.md) | x |\n", [3]),          # a Markdown escape
    (HEAD + "| T1 | next | [a](https://x.org/a_\\(b\\)) | x |\n", [3]),
])
def test_a_table_that_cannot_be_kept_is_refused(text, lines):
    assert bad_lines(TODOS, text) == lines


@pytest.mark.parametrize(("typed", "written"), [
    ("https://en.wikipedia.org/wiki/Foo_(bar)", "https://en.wikipedia.org/wiki/Foo_%28bar%29"),
    ("https://x.org/my page", "https://x.org/my%20page"),
    ("./todos/a(1).md", "./todos/a%281%29.md"),
    ("./todos/my notes (old).md", "./todos/my%20notes%20%28old%29.md"),
    ("./todos/the 'new' one.md", "./todos/the%20'new'%20one.md"),
])
def test_a_typed_link_that_encoding_leaves_in_place_is_accepted(typed, written):
    table = parse(TODOS, HEAD + f"| T1 | next | [a]({typed}) | x |\n")
    assert table.rows[0].link == typed
    assert render(TODOS, table) == HEAD + f"| T1 | next | [a]({written}) | x |\n"


def test_a_url_keeps_its_query_and_fragment():
    text = HEAD + "| T1 | next | [a](https://x.org/p?q=1&r=%20#part) | x |\n"
    assert render(TODOS, parse(TODOS, text)) == text


def test_a_refusal_gives_the_text_of_each_line():
    with pytest.raises(ThreadRefused) as info:
        parse(TODOS, HEAD + "stray\n")
    assert info.value.details["lines"] == [(3, "stray")]
