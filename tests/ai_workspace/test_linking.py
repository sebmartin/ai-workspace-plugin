"""Linking and unlinking two schema 3 threads."""

import shutil
from pathlib import Path

import pytest
from ai_workspace.catalog import archive_thread, create_thread
from ai_workspace.linking import Unlinked, link, unlink
from ai_workspace.threads.v3 import ThreadRefused, links

ROLES = [("Child", "Parent"), ("Parent", "Child"), ("Related", "Related")]


@pytest.fixture
def pair(storage):
    """Two new threads, `a` and `b`."""
    return create_thread(storage, "a"), create_thread(storage, "b")


def _readme(workspace: Path, name: str) -> Path:
    return workspace / "threads" / name / "README.md"


def _both(workspace: Path) -> list[bytes]:
    return [_readme(workspace, name).read_bytes() for name in ("a", "b")]


def _files(workspace: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in workspace.rglob("*") if path.is_file()}


def _linked(thread) -> list[tuple[str, str | None]]:
    return [(found.role, found.name) for found in links(thread)]


def _set_parent(workspace: Path, name: str, value: str) -> None:
    readme = _readme(workspace, name)
    line = f"**Parent Thread**: {value}".encode()
    readme.write_bytes(readme.read_bytes().replace(b"**Parent Thread**: None", line))


def _set_marker(workspace: Path, name: str, marker: bytes) -> None:
    (workspace / "threads" / name / "schema-version").write_bytes(marker)


@pytest.mark.parametrize(("role", "opposite"), ROLES)
@pytest.mark.parametrize("from_the_other_side", [False, True])
def test_a_link_is_on_both_sides_and_unlinks_from_either(
    storage, workspace, pair, role, opposite, from_the_other_side
):
    a, b = pair
    before = _both(workspace)

    link(storage, "a", role, "b")

    assert _linked(a) == [(role, "b")]
    assert _linked(b) == [(opposite, "a")]
    if from_the_other_side:
        assert unlink(storage, "b", opposite, "a") == Unlinked("a")
    else:
        assert unlink(storage, "a", role, "b") == Unlinked("b")
    assert _both(workspace) == before


def test_the_parent_can_be_removed_without_naming_it(storage, workspace, pair):
    before = _both(workspace)
    link(storage, "b", "Parent", "a")

    assert unlink(storage, "b", "Parent") == Unlinked("a")
    assert _both(workspace) == before


@pytest.mark.parametrize(
    ("older", "target"),
    [
        ("Q3 planning", "Q3%20planning"),
        ("notes [old]", "notes%20[old]"),
        ("Q3\u00a0planning", "Q3\u00a0planning"),
    ],
)
def test_threads_with_older_names_can_be_linked(storage, workspace, older, target):
    create_thread(storage, "a")
    shutil.copytree(workspace / "threads" / "a", workspace / "threads" / older)

    link(storage, "a", "Parent", older)
    link(storage, "a", "Parent", older)

    assert f"(../{target}/README.md)".encode() in _readme(workspace, "a").read_bytes()
    assert unlink(storage, older, "Child", "a") == Unlinked("a")


@pytest.mark.parametrize("parent", ["[c](../c/README.md)", "the old plan"])
@pytest.mark.parametrize(("name", "role", "other"), [("a", "Child", "b"), ("b", "Parent", "a")])
def test_a_second_parent_is_refused(
    storage, workspace, pair, refused, parent, name, role, other
):
    _set_parent(workspace, "b", parent)

    with refused("HAS_PARENT") as info:
        link(storage, name, role, other)

    assert info.value.details == {"thread": "b", "parent": parent}


@pytest.mark.parametrize("nth", [1, 2])
def test_repeating_a_link_that_stopped_partway_finishes_it(
    storage, pair, fail_write, monkeypatch, nth
):
    a, b = pair
    fail_write("README.md", nth)
    with pytest.raises(OSError):
        link(storage, "a", "Child", "b")
    # The first README is the one of the thread named first.
    assert _linked(a) == ([] if nth == 1 else [("Child", "b")])
    assert _linked(b) == []
    monkeypatch.undo()

    link(storage, "a", "Child", "b")

    assert _linked(a) == [("Child", "b")]
    assert _linked(b) == [("Parent", "a")]


def test_a_thread_is_not_linked_to_itself(storage, pair, refused):
    with refused("LINK_TO_ITSELF") as info:
        link(storage, "a", "Related", "a")
    assert info.value.details == {"thread": "a"}
    with refused("LINK_TO_ITSELF"):
        unlink(storage, "a", "Related", "a")


@pytest.mark.parametrize(("name", "other", "gone"), [("a", "c", "c"), ("c", "a", "c")])
def test_a_missing_thread_is_not_linked(storage, pair, refused, name, other, gone):
    with refused("NO_SUCH_THREAD") as info:
        link(storage, name, "Child", other)
    assert info.value.details == {"thread": gone}


def test_an_archived_thread_is_not_linked(storage, pair, refused):
    archive_thread(storage, "b")

    with refused("NO_SUCH_THREAD") as info:
        link(storage, "a", "Child", "b")
    assert info.value.details == {"thread": "b"}


@pytest.mark.parametrize(
    ("marker", "code", "details"),
    [
        (b"2\n", "NEEDS_MIGRATION", {"schema": 2}),
        (b"4\n", "SCHEMA_TOO_NEW", {"schema": 4}),
        (b"three\n", "UNREADABLE_SCHEMA", {}),
    ],
)
@pytest.mark.parametrize("changed", ["a", "b"])
def test_both_threads_have_to_be_schema_3(
    storage, workspace, pair, refused, marker, code, details, changed
):
    _set_marker(workspace, changed, marker)

    with refused(code) as info:
        link(storage, "a", "Child", "b")

    assert info.value.details == {"thread": changed, **details}


def test_unlinking_in_a_thread_of_another_schema_is_refused(
    storage, workspace, pair, refused
):
    link(storage, "a", "Child", "b")
    _set_marker(workspace, "b", b"2\n")

    with refused("NEEDS_MIGRATION"):
        unlink(storage, "b", "Parent")


def _archive(storage, workspace):
    archive_thread(storage, "a")


def _delete(storage, workspace):
    shutil.rmtree(workspace / "threads" / "a")


def _age(storage, workspace):
    _set_marker(workspace, "a", b"2\n")


@pytest.mark.parametrize(
    ("leave", "code"),
    [(_archive, "NO_SUCH_THREAD"), (_delete, "NO_SUCH_THREAD"), (_age, "NEEDS_MIGRATION")],
)
def test_a_link_to_a_parent_that_cannot_change_can_be_removed(
    storage, workspace, pair, leave, code
):
    _, b = pair
    link(storage, "b", "Parent", "a")
    leave(storage, workspace)
    before = _files(workspace)

    assert unlink(storage, "b", "Parent") == Unlinked("a", code)

    after = _files(workspace)
    assert [path for path in after if after[path] != before.get(path)] == [
        _readme(workspace, "b")
    ]
    assert after.keys() == before.keys()
    assert _linked(b) == []
    create_thread(storage, "c")
    link(storage, "b", "Parent", "c")
    assert _linked(b) == [("Parent", "c")]


@pytest.mark.parametrize("value", ["the old plan", "[b](../b/README.md)"])
def test_a_parent_line_that_names_no_other_thread_is_cleared(
    storage, workspace, pair, value
):
    before = _both(workspace)
    _set_parent(workspace, "b", value)

    assert unlink(storage, "b", "Parent") == Unlinked(None)
    assert _both(workspace) == before


@pytest.mark.parametrize(("role", "other"), [("Child", "b"), ("Related", "c")])
def test_unlinking_what_neither_has_is_refused(storage, pair, refused, role, other):
    with refused("NOT_LINKED") as info:
        unlink(storage, "a", role, other)
    assert info.value.details == {"thread": "a", "other": other}


def test_unlinking_a_parent_that_is_not_there_is_refused(storage, pair, refused):
    with refused("NOT_LINKED") as info:
        unlink(storage, "a", "Parent")
    assert info.value.details == {"thread": "a", "other": None}


def test_naming_another_parent_leaves_the_one_there(storage, pair, refused):
    create_thread(storage, "c")
    link(storage, "b", "Parent", "a")

    with refused("NOT_LINKED"):
        unlink(storage, "b", "Parent", "c")


@pytest.mark.parametrize(("name", "role", "other"), [("a", "Child", "b"), ("b", "Parent", "a")])
def test_a_link_that_only_one_side_has_is_removed(
    storage, workspace, pair, name, role, other
):
    before = _both(workspace)
    link(storage, "a", "Child", "b")
    _readme(workspace, "b").write_bytes(before[1])

    assert unlink(storage, name, role, other) == Unlinked(other)
    assert _both(workspace) == before


def test_a_parent_that_changed_since_it_was_read_is_refused(
    storage, workspace, pair, monkeypatch
):
    create_thread(storage, "c")
    link(storage, "b", "Parent", "a")
    hold = storage.hold

    def change_then_hold(*keys):
        readme = _readme(workspace, "b")
        readme.write_bytes(readme.read_bytes().replace(b"[a](../a/", b"[c](../c/"))
        return hold(*keys)

    monkeypatch.setattr(storage, "hold", change_then_hold)

    with pytest.raises(ThreadRefused) as info:
        unlink(storage, "b", "Parent")

    assert info.value.code == "STALE"
    assert b"[c](../c/README.md)" in _readme(workspace, "b").read_bytes()
