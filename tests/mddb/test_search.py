"""Finding documents by name and by what is in them."""

import os
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import pytest
from mddb import Found, GrepLine, GrepResult, LocalFiles, local
from mddb import search as search_module
from mddb.search import matches_glob


def put(folder: Path, name: str, content: str | bytes = "needle\n") -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def globbed(storage: LocalFiles, path: str, pattern: str = "**") -> list[str]:
    return [found.key for found in storage.glob(pattern, path)]


def grepped(storage: LocalFiles, path: str) -> list[str]:
    return storage.grep("needle", path).keys


@pytest.mark.parametrize(
    ("pattern", "relative", "expected"),
    [
        ("*.md", "a.md", True),
        ("*.md", "d/a.md", False),
        ("**/*.md", "a.md", True),
        ("**/*.md", "d/a.md", True),
        ("d/**", "d/x/a.md", True),
        ("d/*/a.md", "d/x/a.md", True),
        ("d/*/a.md", "d/x/y/a.md", False),
        ("*.{md,txt}", "a.txt", True),
        ("*.{md,txt}", "a.py", False),
        ("{a,{b,c}}.md", "c.md", True),
        ("[ab].md", "b.md", True),
        ("*.MD", "a.md", False),
    ],
)
def test_matches_glob(pattern: str, relative: str, expected: bool):
    assert matches_glob(relative, pattern) is expected


def test_glob_gives_keys_and_times(storage, root: Path, refused):
    names = ["d/b.md", "d/a.md", "d/sub/c.md"]
    for when, name in enumerate(names, start=1):
        os.utime(put(root, name), (when, when * 1000))
    put(root, "d/other.txt")
    (root / "d" / "folder.md").mkdir()

    found = storage.glob("**/*.md", "w//d/")

    assert found == [
        Found("w/d/a.md", 2000.0),
        Found("w/d/b.md", 1000.0),
        Found("w/d/sub/c.md", 3000.0),
    ]
    assert found[0].modified == (root / "d" / "a.md").stat().st_mtime
    with refused("NOT_FOUND"):
        storage.glob("*", "w/missing")


def test_searches_skip_dot_names_and_node_modules(storage, root: Path):
    for name in [".git/a.md", ".hidden.md", "node_modules/a.md", "a.md"]:
        put(root, name)

    for search in (globbed, grepped):
        assert search(storage, "w") == ["w/a.md"]
        assert search(storage, "w/.git") == ["w/.git/a.md"]
        assert search(storage, "w/node_modules") == ["w/node_modules/a.md"]


def test_searches_follow_only_the_linked_folders(
    storage, root: Path, tmp_path: Path, symlink, refused
):
    linked, outside = tmp_path / "elsewhere", tmp_path / "outside"
    put(linked, "d/a.md")
    put(outside, "b.md")
    symlink(root / "linked", linked)
    symlink(root / "out", outside)
    symlink(root / "file.md", outside / "b.md")

    for search in (globbed, grepped):
        assert search(storage, "w") == ["w/linked/d/a.md"]
        assert search(storage, "w/linked") == ["w/linked/d/a.md"]
        for path in ("w/out", "w/file.md"):
            with refused("OUTSIDE"):
                search(storage, path)


def test_searches_leave_out_a_folder_that_cannot_be_read(
    storage, root: Path, monkeypatch: pytest.MonkeyPatch
):
    put(root, "closed/a.md")
    put(root, "b.md")
    scandir = os.scandir

    # Not chmod, which root and Windows ignore.
    def deny(folder: Path):
        if folder.name == "closed":
            raise PermissionError(folder)
        return scandir(folder)

    monkeypatch.setattr(os, "scandir", deny)

    assert globbed(storage, "w") == ["w/b.md"]
    assert grepped(storage, "w") == ["w/b.md"]


def test_grep_leaves_out_a_document_that_cannot_be_opened(
    storage, root: Path, monkeypatch: pytest.MonkeyPatch
):
    put(root, "a.md")
    put(root, "b.md")

    def deny(path: Path, mode: str):
        if path.name == "a.md":
            raise PermissionError(path)
        return open(path, mode)

    monkeypatch.setattr(search_module, "open", deny, raising=False)

    assert grepped(storage, "w") == ["w/b.md"]


def test_searches_leave_out_a_document_gone_since_the_walk(
    storage, root: Path, monkeypatch: pytest.MonkeyPatch
):
    def remove_then_match(relative: str, pattern: str) -> bool:
        if relative == "a.md":
            (root / "a.md").unlink()
        return True

    # Both searches match names between finding a document and reading it.
    monkeypatch.setattr(local, "matches_glob", remove_then_match)
    put(root, "b.md")

    put(root, "a.md")
    assert globbed(storage, "w") == ["w/b.md"]
    put(root, "a.md")
    assert storage.grep("needle", "w", glob="*").keys == ["w/b.md"]


def test_searches_leave_out_a_link_that_cannot_be_followed(storage, root: Path, symlink):
    put(root, "a.md")
    symlink(root / "linked", root / "linked")  # a loop

    assert globbed(storage, "w") == ["w/a.md"]
    assert grepped(storage, "w") == ["w/a.md"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="there are no FIFOs here")
def test_searches_leave_out_what_is_not_a_regular_file(storage, root: Path, refused):
    os.mkfifo(root / "pipe.md")

    assert globbed(storage, "w") == []
    assert grepped(storage, "w") == []
    with refused("NOT_FOUND"):
        grepped(storage, "w/pipe.md")


def test_output_modes(storage, root: Path):
    put(root, "a.md", "one\ntwo\none one\n")
    put(root, "b.md", "none\n")
    put(root, "c.md", "two\n")

    assert storage.grep("one", "w") == GrepResult(["w/a.md", "w/b.md"], [], {}, False)
    assert storage.grep("one", "w", output_mode="count") == GrepResult(
        [], [], {"w/a.md": 2, "w/b.md": 1}, False
    )
    assert storage.grep("one", "w", output_mode="content") == GrepResult(
        [],
        [
            GrepLine("w/a.md", 1, "one", True),
            GrepLine("w/a.md", 3, "one one", True),
            GrepLine("w/b.md", 1, "none", True),
        ],
        {},
        False,
    )


def test_context_lines(storage, root: Path):
    put(root, "a.md", "1\n2\nX\n4\nX\n6\n7\n")

    result = storage.grep("X", "w", output_mode="content", before=1, after=1)

    assert [(line.line, line.text, line.match) for line in result.lines] == [
        (2, "2", False),
        (3, "X", True),
        (4, "4", False),
        (5, "X", True),
        (6, "6", False),
    ]


def test_filters(storage, root: Path):
    for name in ["a.md", "d/b.md", "d/sub/c.md", "e.py", "f.yml", "g.yaml"]:
        put(root, name)

    def keys(path: str = "w", **filters: str) -> list[str]:
        return storage.grep("needle", path, **filters).keys

    assert keys(glob="*.md") == ["w/a.md", "w/d/b.md", "w/d/sub/c.md"]
    assert keys(glob="d/*.md") == ["w/d/b.md"]
    assert keys("w/d", glob="sub/*.md") == ["w/d/sub/c.md"]
    assert keys("w/a.md", glob="*.md") == ["w/a.md"]
    assert keys(type="md") == ["w/a.md", "w/d/b.md", "w/d/sub/c.md"]
    assert keys(type="py") == ["w/e.py"]
    assert keys(type="yaml") == ["w/f.yml", "w/g.yaml"]
    assert keys(type="yml") == ["w/f.yml"]


def test_ignore_case_and_only_matching(storage, root: Path):
    put(root, "a.md", "ONE and one\nnothing\n")

    result = storage.grep(
        "o(n)e", "w", output_mode="content", ignore_case=True, only_matching=True, before=1
    )

    assert result.lines == [
        GrepLine("w/a.md", 1, "ONE", True),
        GrepLine("w/a.md", 1, "one", True),
    ]
    assert storage.grep("o(n)e", "w", output_mode="count").counts == {"w/a.md": 1}
    for multiline in (False, True):
        empty = storage.grep(
            "x*", "w", output_mode="content", only_matching=True, multiline=multiline
        )
        assert empty.lines == []


def test_multiline(storage, root: Path):
    put(root, "a.md", "a\nb\nc\n")

    def lines(pattern: str, **options: bool) -> list[tuple[int, str]]:
        result = storage.grep(pattern, "w", output_mode="content", **options)
        return [(line.line, line.text) for line in result.lines]

    assert lines("a.b") == []
    assert lines("a.b", multiline=True) == [(1, "a"), (2, "b")]
    assert lines("a.b", multiline=True, only_matching=True) == [(1, "a\nb")]
    assert lines("b\n", multiline=True) == [(2, "b")]
    assert lines("^c$", multiline=True) == [(3, "c")]


def test_multiline_has_no_line_after_the_last_break(storage, root: Path):
    put(root, "a.md", "a\n")
    put(root, "empty.md", "")
    put(root, "open.md", "a")

    counts = storage.grep(r"\Z", "w", multiline=True, output_mode="count").counts

    assert counts == {"w/open.md": 1}


@pytest.mark.parametrize(
    ("output_mode", "entries"),
    [
        ("files_with_matches", lambda result: result.keys),
        ("content", lambda result: [line.key for line in result.lines]),
        ("count", lambda result: list(result.counts)),
    ],
)
def test_limit_and_offset(storage, root: Path, output_mode, entries: Callable):
    for name in ["a.md", "b.md", "c.md"]:
        put(root, name)

    def page(limit: int | None, offset: int) -> tuple[list[str], bool]:
        result = storage.grep("needle", "w", output_mode=output_mode, limit=limit, offset=offset)
        return entries(result), result.more

    assert page(1, 1) == (["w/b.md"], True)
    assert page(1, 2) == (["w/c.md"], False)
    assert page(None, 1) == (["w/b.md", "w/c.md"], False)
    assert page(0, 0) == ([], True)


def test_line_numbers_agree_with_read(storage, root: Path):
    put(root, "a.md", b"a\x0cb\r\nc\xe2\x80\xa8d\r\nX\r\n")

    result = storage.grep("^X$", "w/a.md", output_mode="content")

    assert result.lines == [GrepLine("w/a.md", 3, "X", True)]
    assert storage.read("w/a.md", 3, 1).content == "X\n"


def test_grep_one_document_and_refusals(storage, root: Path, refused):
    put(root, "d/a.md")
    put(root, "d/b.md")

    assert storage.grep("needle", "w/d/a.md").keys == ["w/d/a.md"]
    with refused("NOT_FOUND"):
        storage.grep("needle", "w/missing")
    with refused("BAD_PATTERN"):
        storage.grep("(", "w")
    for arguments in (
        {"output_mode": "lines"},
        {"limit": -1},
        {"offset": -1},
        {"before": -1},
        {"after": -1},
    ):
        with pytest.raises(ValueError):
            storage.grep("needle", "w", **arguments)


def test_searches_are_refused_after_a_hold_ends(storage, root: Path):
    put(root, "a.md")

    with storage.hold("w/a.md") as held:
        assert held.grep("needle", "w").keys == ["w/a.md"]
        assert [found.key for found in held.glob("*", "w")] == ["w/a.md"]

    with pytest.raises(RuntimeError):
        held.grep("needle", "w")
    with pytest.raises(RuntimeError):
        held.glob("*", "w")


def test_grep_does_not_read_a_large_binary_whole(storage, root: Path):
    with open(root / "big.bin", "wb") as file:
        file.truncate(1 << 30)
    put(root, "a.md")
    put(root, "latin.md", b"needle \xe9\n")

    tracemalloc.start()
    try:
        keys = storage.grep("needle", "w").keys
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert keys == ["w/a.md"]
    assert peak < 10 * 1024 * 1024


def calls(storage: LocalFiles, key: str, version: str) -> list[Callable[[], object]]:
    """Every command, on `key` wherever it takes one."""

    def hold() -> None:
        with storage.hold(key):
            pass

    return [
        lambda: storage.read(key),
        lambda: storage.write(key, "new\n"),
        lambda: storage.write(key, "new\n", version),
        lambda: storage.edit(key, "needle", "new", version),
        lambda: storage.insert(key, "new\n", version=version),
        lambda: storage.replace(key, "needle", "new", version),
        lambda: storage.move(key, "w/free.md", version),
        lambda: storage.move("w/a.md", key, version),
        lambda: storage.delete(key, version),
        lambda: storage.move_prefix(key, "w/free"),
        lambda: storage.move_prefix("w/d", key),
        lambda: storage.grep("needle", key),
        lambda: storage.glob("*", key),
        lambda: storage.frontmatter(key),
        lambda: storage.set_frontmatter(key, {"title": "new"}, version),
        hold,
    ]


@pytest.mark.parametrize("key", ["w/../x.md", "w/out/x.md"])
def test_every_command_refuses_keys_that_lead_out(
    storage, root: Path, tmp_path: Path, symlink, refused, key: str
):
    outside = tmp_path / "outside"
    put(outside, "x.md")
    put(tmp_path, "x.md")
    put(root, "a.md")
    put(root, "d/b.md")
    symlink(root / "out", outside)
    version = storage.read("w/a.md").version

    for call in calls(storage, key, version):
        with refused("OUTSIDE"):
            call()

    assert [path.name for path in outside.iterdir()] == ["x.md"]
    for path in (outside / "x.md", tmp_path / "x.md", root / "a.md", root / "d" / "b.md"):
        assert path.read_bytes() == b"needle\n"


def test_the_commands_work_in_a_linked_folder(tmp_path: Path, symlink):
    real, elsewhere = tmp_path / "real", tmp_path / "elsewhere"
    real.mkdir()
    elsewhere.mkdir()
    symlink(tmp_path / "w", real)
    symlink(real / "linked", elsewhere)
    storage = LocalFiles({"w": tmp_path / "w"}, links=("linked",), lock_timeout=5)

    version = storage.write("w/linked/d/a.md", "one\n").version
    version = storage.edit("w/linked/d/a.md", "one", "two", version).version
    with storage.hold("w/linked/d/a.md") as held:
        version = held.insert("w/linked/d/a.md", "three\n", version=version).version
    assert (elsewhere / "d" / "a.md").read_bytes() == b"two\nthree\n"
    assert storage.grep("three", "w").keys == ["w/linked/d/a.md"]
    assert globbed(storage, "w") == ["w/linked/d/a.md"]

    storage.move("w/linked/d/a.md", "w/linked/b.md", version)
    assert (elsewhere / "b.md").read_bytes() == b"two\nthree\n"
    storage.delete("w/linked/b.md", version)
    assert not (elsewhere / "b.md").exists()
