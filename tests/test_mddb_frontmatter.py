"""Reading and rewriting the block of fields at the top of a document."""

import datetime

import pytest

BOM = b"\xef\xbb\xbf"
LONG = "word " * 59 + "stop."  # 300 characters


@pytest.mark.parametrize(
    "body",
    [b"\n\n\nbody\n", b"body", b"", b"a\r\nb\r\n", b"a\r\nb\nc\r\n", b"---\nx\n---\n"],
)
@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_the_body_is_byte_identical(storage, root, body, eol):
    head = eol.join([b"---", b"title: old", b"---  ", b""])
    (root / "a.md").write_bytes(head + body)
    storage.set_frontmatter("w/a.md", {"title": "new"}, storage.read("w/a.md").version)
    expected = eol.join([b"---", b'title: "new"', b"---  ", b""])
    assert (root / "a.md").read_bytes() == expected + body


def test_untouched_fields_keep_order_quoting_and_length(storage, root):
    kept = f"zeta: 'single'\n# a comment\nalpha: plain\nlong: {LONG}\n".encode()
    (root / "a.md").write_bytes(b"---\n" + kept + b"---\nbody\n")
    written = storage.set_frontmatter("w/a.md", {"new": 1}, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"---\n" + kept + b"new: 1\n---\nbody\n"
    assert written.version == storage.read("w/a.md").version


@pytest.mark.parametrize(
    "value",
    [
        "Fix login bug #42: again",
        "2026-01-01",
        "yes",
        "a\nb",
        'quo"te \\',
        "émoji 🎉",
        LONG,
        "a\r\nb\u2028c\x85d\n---\ne",
    ],
)
def test_text_reads_back_whole(storage, value):
    version = storage.write("w/a.md", "body\n").version
    nested = {"z": value, "a": [value]}
    fields = {"title": value, "list": [value], "map": nested}
    storage.set_frontmatter("w/a.md", fields, version)
    assert storage.frontmatter("w/a.md", "title").fields == {"title": value}
    read = storage.frontmatter("w/a.md").fields
    assert read == fields
    assert list(read["map"]) == ["z", "a"]


def test_fields_come_back_as_plain_values_with_the_version(storage, root):
    (root / "a.md").write_bytes(b"---\nn: 3\ntags:\n- x\nwhen: 2026-01-02\n---\nbody\n")
    found = storage.frontmatter("w/a.md")
    assert found.fields == {"n": 3, "tags": ["x"], "when": datetime.date(2026, 1, 2)}
    assert found.version == storage.read("w/a.md").version
    assert storage.frontmatter("w/a.md", "gone").fields == {}


def test_none_removes_a_field(storage, root):
    (root / "a.md").write_bytes(b"---\na: 1\nb: 2\n---\nbody\n")
    version = storage.read("w/a.md").version
    version = storage.set_frontmatter("w/a.md", {"a": None}, version).version
    assert (root / "a.md").read_bytes() == b"---\nb: 2\n---\nbody\n"
    storage.set_frontmatter("w/a.md", {"b": None}, version)
    assert (root / "a.md").read_bytes() == b"---\n---\nbody\n"


@pytest.mark.parametrize(
    "before",
    [b"---\ntags:\n  - x\n---\nbody\n", b"---\n---\nbody\n", b"body\n", b"---\n- a\n---\n"],
)
def test_removing_an_absent_field_changes_nothing(storage, root, before):
    (root / "a.md").write_bytes(before)
    version = storage.read("w/a.md").version
    assert storage.set_frontmatter("w/a.md", {"gone": None}, version).version == version
    assert (root / "a.md").read_bytes() == before


def test_write_with_fields(storage, root, refused):
    fields = {"title": "T: #1", "n": 3, "gone": None}
    written = storage.write("w/a.md", "body\n", fields=fields)
    assert (root / "a.md").read_bytes() == b'---\ntitle: "T: #1"\nn: 3\n---\nbody\n'
    (root / "a.md").write_bytes(b"old\r\n")
    with refused("STALE"):
        storage.write("w/a.md", "new\n", written.version, fields={"n": 1})
    storage.write("w/a.md", "new\n", storage.read("w/a.md").version, fields={"n": 1})
    assert (root / "a.md").read_bytes() == b"---\r\nn: 1\r\n---\r\nnew\r\n"
    storage.write("w/b.md", "body\n", fields={"gone": None})
    assert (root / "b.md").read_bytes() == b"body\n"
    with pytest.raises(ValueError):
        storage.write("w/c.md", b"body\n", fields={"n": 1})
    assert not (root / "c.md").exists()


@pytest.mark.parametrize(
    "block",
    [
        "title: a: b",
        "title: [",
        "a: 1\na: 2",
        "created: 2026-02-31",
        "**Status**: done",
        "a: !!bool foo",
        "a: !!float ''",
    ],
)
def test_an_invalid_block_is_refused(storage, root, refused, block):
    data = f"---\n{block}\n---\nbody\n".encode()
    (root / "a.md").write_bytes(data)
    version = storage.read("w/a.md").version
    with refused("FRONTMATTER_UNPARSEABLE") as info:
        storage.frontmatter("w/a.md")
    assert "not valid YAML" in info.value.message
    for fields in ({"title": "T"}, {"gone": None}):
        with refused("FRONTMATTER_UNPARSEABLE") as info:
            storage.set_frontmatter("w/a.md", fields, version)
        assert "not valid YAML" in info.value.message
    assert (root / "a.md").read_bytes() == data
    assert storage.read("w/a.md").content == data.decode()


@pytest.mark.parametrize("data", [b"---\ntitle: x\nbody\n", b"---", b"---\n"])
def test_a_block_with_no_closing_line(storage, root, refused, data):
    (root / "a.md").write_bytes(data)
    found = storage.frontmatter("w/a.md")
    assert found.fields == {}
    for fields in ({"title": "T"}, {"gone": None}):
        with refused("FRONTMATTER_UNPARSEABLE") as info:
            storage.set_frontmatter("w/a.md", fields, found.version)
        assert "no closing" in info.value.message
    assert (root / "a.md").read_bytes() == data


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"---\n---\nx", b'---\ntitle: "T"\n---\nx'),
        (b"x\n", b'---\ntitle: "T"\n---\nx\n'),
        (b"", b'---\ntitle: "T"\n---\n'),
        (b"---\n- a\n---\nx", b'---\ntitle: "T"\n---\n---\n- a\n---\nx'),
        (b"---\n~\n---\nx", b'---\ntitle: "T"\n---\n---\n~\n---\nx'),
        (b"---\n# note\n---\nx", b'---\n# note\ntitle: "T"\n---\nx'),
    ],
)
def test_blocks_without_fields(storage, root, before, after):
    (root / "a.md").write_bytes(before)
    found = storage.frontmatter("w/a.md")
    assert found.fields == {}
    storage.set_frontmatter("w/a.md", {"title": "T"}, found.version)
    assert (root / "a.md").read_bytes() == after


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"---\ntitle: old\n---\nx\n", b'---\ntitle: "T"\n---\nx\n'),
        (b"x\n", b'---\ntitle: "T"\n---\nx\n'),
    ],
)
def test_a_byte_order_mark_is_kept(storage, root, before, after):
    (root / "a.md").write_bytes(BOM + before)
    found = storage.frontmatter("w/a.md")
    assert found.fields == ({"title": "old"} if before.startswith(b"---") else {})
    storage.set_frontmatter("w/a.md", {"title": "T"}, found.version)
    assert (root / "a.md").read_bytes() == BOM + after
    assert storage.frontmatter("w/a.md").fields == {"title": "T"}


def test_frontmatter_refuses_binary_missing_and_old(storage, root, refused):
    data = b"---\na: \0\n---\n"
    (root / "a.md").write_bytes(data)
    version = storage.read("w/a.md").version
    with refused("BINARY"):
        storage.frontmatter("w/a.md")
    with refused("BINARY"):
        storage.set_frontmatter("w/a.md", {"a": 1}, version)
    assert (root / "a.md").read_bytes() == data
    with refused("NOT_FOUND"):
        storage.frontmatter("w/none.md")
    with refused("STALE"):
        storage.set_frontmatter("w/a.md", {"a": 1}, "old")


def test_frontmatter_through_a_hold(storage):
    storage.write("w/a.md", "body\n")
    with storage.hold("w/a.md") as held:
        version = held.frontmatter("w/a.md").version
        held.set_frontmatter("w/a.md", {"n": 1}, version)
        assert held.frontmatter("w/a.md").fields == {"n": 1}
    with pytest.raises(RuntimeError):
        held.frontmatter("w/a.md")


@pytest.mark.parametrize(
    ("block", "fields", "after"),
    [
        ("a: 1\n# about b\nb: 2\n", {"a": None}, "# about b\nb: 2\n"),
        ("tags:\n- x\n# about b\nb: 2\n", {"tags": ["y"]}, 'tags:\n- "y"\n# about b\nb: 2\n'),
        ("tags:\n- x\n# about b\nb: 2\n", {"tags": None}, "# about b\nb: 2\n"),
        ("# head\na: 1\n", {"a": None}, "# head\n"),
        ("a: 1\n# tail\n", {"a": None}, "# tail\n"),
        ("# head\na: 1\n# about b\nb: 2\n", {"a": None, "b": None}, "# head\n# about b\n"),
        ("m:\n  k: 1\n  # inside\n  j: 2\nb: 2\n", {"m": None}, "# inside\nb: 2\n"),
        (
            "s: |\n  # text\nt:\n- x\n# about b\nb: 2\n",
            {"t": None},
            "s: |\n  # text\n# about b\nb: 2\n",
        ),
        ("s: |\n  # text\nb: 2\n", {"s": None}, "b: 2\n"),
        ("a: old  # why\nb: 2\n", {"a": "new"}, 'a: "new" # why\nb: 2\n'),
        ("a: |\n  t\n# about b\nb: 2\n", {"a": "new"}, 'a: "new"\n# about b\nb: 2\n'),
        # Left on the field, these comments make ruamel.yaml raise, or write invalid YAML.
        (
            "a: |  # e\n  text\n# about b\nb: 2\n",
            {"a": {"m": 1}},
            "a:\n  m: 1\n# about b\nb: 2\n",
        ),
        (
            "a:\n  - x\nb:  # e\n- x\n- y\n# about c\nc:\n  - x\n",
            {"b": [], "c": "v"},
            'a:\n- x\nb: []\n# about c\nc: "v"\n',
        ),
    ],
)
def test_comment_lines_stay_when_fields_change(storage, root, block, fields, after):
    (root / "a.md").write_bytes(f"---\n{block}---\nbody\n".encode())
    storage.set_frontmatter("w/a.md", fields, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == f"---\n{after}---\nbody\n".encode()


@pytest.mark.parametrize(
    "block",
    ["base: &d {x: 1, y: 2}\n<<: *d\n", "base: &d {x: 1, y: 2}\n<<: *d\nx: 3\n"],
)
def test_none_removes_a_field_that_a_merge_key_supplies(storage, root, block):
    (root / "a.md").write_bytes(f"---\n# head\n{block}---\n".encode())
    storage.set_frontmatter("w/a.md", {"x": None}, storage.read("w/a.md").version)
    assert storage.frontmatter("w/a.md").fields == {"base": {"x": 1, "y": 2}, "y": 2}
    assert (root / "a.md").read_bytes().startswith(b"---\n# head\n")


@pytest.mark.parametrize(
    "block",
    [
        "base: &d {x: 1}\n<<: *d\nz: 1  # why\n",
        "base: &d {x: 1}\nz: 1  # why\n<<: *d\n",
    ],
)
def test_a_merge_supplied_field_goes_without_taking_comments(storage, root, block):
    (root / "a.md").write_bytes(f"---\n{block}---\n".encode())
    storage.set_frontmatter("w/a.md", {"x": None}, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"---\nbase: {x: 1}\nz: 1  # why\n---\n"


def test_nested_aliases_are_not_expanded(storage, root):
    # Written out in full, the last of these lists has 9**10 items.
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 9)}]" for n in range(1, 10)]
    block = "# note\n" + "\n".join([*lines, "b: *a9"]) + "\n"
    (root / "a.md").write_bytes(f"---\n{block}---\n".encode())
    storage.set_frontmatter("w/a.md", {"z": 1}, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == f"---\n{block}z: 1\n---\n".encode()


@pytest.mark.parametrize(
    ("block", "fields", "after"),
    [
        ("b: |\n  t\nc: \n  # i7\nd: 2\n", {"c": None}, "b: |\n  t\n# i7\nd: 2\n"),
        (
            "l:\n  - >\n    t\n  # note\nd: 1\n",
            {"d": 2},
            "l:\n- >\n  t\n# note\nd: 2\n",
        ),
    ],
)
def test_a_comment_does_not_move_into_block_text(storage, root, block, fields, after):
    (root / "a.md").write_bytes(f"---\n{block}---\n".encode())
    before = storage.frontmatter("w/a.md")
    storage.set_frontmatter("w/a.md", fields, before.version)
    assert (root / "a.md").read_bytes() == f"---\n{after}---\n".encode()
    kept = {name: value for name, value in before.fields.items() if name not in fields}
    assert {n: v for n, v in storage.frontmatter("w/a.md").fields.items() if n in kept} == kept


@pytest.mark.parametrize(
    "fields",
    [{"z": "\ud800"}, {"z": ["\ud800"]}, {"z": {"k": "\ud800"}}, {"\ud800": 1}],
)
def test_text_that_is_not_unicode_touches_nothing(storage, root, fields):
    with pytest.raises(UnicodeEncodeError):
        storage.write("w/a.md", "body\n", fields=fields)
    assert not (root / "a.md").exists()
    version = storage.write("w/a.md", "body\n").version
    with pytest.raises(UnicodeEncodeError):
        storage.set_frontmatter("w/a.md", fields, version)
    assert (root / "a.md").read_bytes() == b"body\n"


def test_one_date_in_two_fields_is_written_out_twice(storage, root):
    day, moment = datetime.date(2026, 1, 2), datetime.datetime(2026, 1, 2, 3, 4)
    fields = {"a": day, "b": day, "c": [moment, moment], "d": {day}, "e": {day}}
    version = storage.write("w/a.md", "body\n", fields=fields).version
    assert b"&" not in (root / "a.md").read_bytes()
    storage.set_frontmatter("w/a.md", {"f": day, "g": day}, version)
    assert b"&" not in (root / "a.md").read_bytes()
    assert storage.frontmatter("w/a.md").fields["g"] == day


@pytest.mark.parametrize(
    "block",
    [
        "summary: >-\n  A long description \n# state of the work\nstate: open\n",
        "related: # threads\n- {}\n- one\n- two\n",
        "r: # c\n- {}\n- x\n- k: 1\n- a: 2\n",
        "a: &a [*a]\n",
    ],
    ids=["folded", "joined", "invalid", "holds-itself"],
)
def test_a_rewrite_that_would_change_another_field_is_refused(storage, root, refused, block):
    data = f"---\n{block}---\nbody\n".encode()
    (root / "a.md").write_bytes(data)
    with refused("FRONTMATTER_UNPARSEABLE"):
        storage.set_frontmatter("w/a.md", {"title": "t"}, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == data


def test_a_value_unequal_to_itself_does_not_stop_a_rewrite(storage, root):
    (root / "a.md").write_bytes(b"---\nn: [.nan]\n---\n")
    storage.set_frontmatter("w/a.md", {"z": 1}, storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"---\nn: [.nan]\nz: 1\n---\n"
