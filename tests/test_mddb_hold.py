"""Keeping documents locked across several calls."""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mddb import LocalFiles, local, locks


def test_two_holders_both_get_their_change_in(lock_kind, root):
    (root / "a.md").write_bytes(b"")

    def add_lines(name: str) -> None:
        storage = LocalFiles({"w": root}, lock_timeout=5)
        for number in range(10):
            with storage.hold("w/a.md") as held:
                document = held.read("w/a.md")
                text = f"{document.content}{name} {number}\n"
                held.write("w/a.md", text, document.version)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(add_lines, ["one", "two"]))
    assert (root / "a.md").read_bytes().count(b"\n") == 20


def test_opposite_orders_both_finish(lock_kind, root):
    (root / "a.md").write_bytes(b"a\n")
    (root / "b.md").write_bytes(b"b\n")

    def hold_both(keys: tuple[str, str]) -> None:
        storage = LocalFiles({"w": root}, lock_timeout=5)
        for _ in range(50):
            with storage.hold(*keys):
                pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        orders = [("w/a.md", "w/b.md"), ("w/b.md", "w/a.md")]
        list(pool.map(hold_both, orders, timeout=10))


def test_an_alias_does_not_change_the_order(storage, root, symlink, monkeypatch):
    """Two calls that name the same files differently still lock them alike."""
    (root / "a.md").write_bytes(b"a\n")
    (root / "b.md").write_bytes(b"b\n")
    symlink(root / "z.md", root / "a.md")
    real = local.locked
    order: list[str] = []

    def record(file, **kwargs):
        order.append(Path(file.name).name)
        return real(file, **kwargs)

    monkeypatch.setattr(local, "locked", record)
    for keys in (("w/a.md", "w/b.md"), ("w/b.md", "w/z.md")):
        with storage.hold(*keys):
            pass
    assert order == ["a.md", "b.md", "a.md", "b.md"]


def test_held_object_writes_held_and_other_documents(lock_kind, storage, root):
    version = storage.write("w/a.md", "one\n").version
    with storage.hold("w/a.md") as held:
        second = held.write("w/a.md", "two\n", version)
        held.write("w/a.md", "three\n", second.version)

        created = held.write("w/b.md", "new\n")
        held.edit("w/b.md", "new", "edited", created.version)

        assert held.read("w/a.md").content == "three\n"
        assert held.read("w/b.md").content == "edited\n"
    assert (root / "a.md").read_bytes() == b"three\n"
    assert (root / "b.md").read_bytes() == b"edited\n"


def test_plain_storage_inside_the_block_is_busy(lock_kind, root, refused):
    storage = LocalFiles({"w": root}, lock_timeout=0.1)
    version = storage.write("w/a.md", "one\n").version
    with storage.hold("w/a.md"):
        with refused("BUSY"):
            storage.write("w/a.md", "two\n", version)
        with refused("BUSY"):
            storage.read("w/a.md")
    assert (root / "a.md").read_bytes() == b"one\n"


def test_versions_are_still_checked(storage, root, refused):
    old = storage.write("w/a.md", "one\n").version
    storage.write("w/a.md", "two\n", old)
    with storage.hold("w/a.md") as held, refused("STALE"):
        held.write("w/a.md", "three\n", old)
    assert (root / "a.md").read_bytes() == b"two\n"


def test_a_held_document_replaced_on_disk_is_stale(storage, root, refused):
    version = storage.write("w/a.md", "one\n").version
    (root / "new.md").write_bytes(b"another\n")
    with storage.hold("w/a.md") as held:
        os.replace(root / "new.md", root / "a.md")
        with refused("STALE"):
            held.write("w/a.md", "two\n", version)
    assert (root / "a.md").read_bytes() == b"another\n"


def test_two_spellings_are_locked_once(lock_kind, root, symlink):
    (root / "a.md").write_bytes(b"one\n")
    symlink(root / "alias.md", root / "a.md")
    storage = LocalFiles({"w": root}, lock_timeout=0.2)
    with storage.hold("w/a.md", "w/alias.md") as held:
        first = held.write("w/a.md", "two\n", held.read("w/a.md").version)
        held.write("w/alias.md", "three\n", first.version)
    assert (root / "a.md").read_bytes() == b"three\n"


def test_a_second_spelling_leaves_no_file_open(lock_kind, storage, root, monkeypatch):
    """Windows can't rename or delete a file that is open."""
    (root / "a.md").write_bytes(b"one\n")
    real = local._open_document
    opened = []

    def record(path, mode):
        opened.append(real(path, mode))
        return opened[-1]

    monkeypatch.setattr(local, "_open_document", record)
    with storage.hold("w/a.md", "w/./a.md"):
        still_open = [file for file in opened if not file.closed]
        # Only a `flock` needs its file kept open.
        assert len(still_open) == (1 if lock_kind == "flock" else 0)


def test_holding_a_missing_document(root, refused):
    storage = LocalFiles({"w": root}, lock_timeout=0.1)
    version = storage.write("w/a.md", "one\n").version
    for keys in (("w/missing.md",), ("w/a.md", "w/missing.md")):
        with refused("NOT_FOUND"), storage.hold(*keys):
            pass
    storage.write("w/a.md", "two\n", version)
    assert not (root / "missing.md").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="an open file can't be removed there")
def test_a_document_deleted_while_hold_waits(storage, root, blocked, refused):
    path = root / "a.md"
    path.write_bytes(b"one\n")

    def hold() -> None:
        with storage.hold("w/a.md"):
            pass

    with ThreadPoolExecutor(max_workers=1) as pool:
        with open(path, "r+b") as file, locks.locked(file, exclusive=True, timeout=1):
            waiter = pool.submit(hold)
            assert blocked.wait(5)
            path.unlink()
        with refused("STALE"):
            waiter.result(timeout=5)


def test_the_object_refuses_calls_after_the_block(storage, root):
    version = storage.write("w/a.md", "one\n").version
    with pytest.raises(KeyError), storage.hold("w/a.md") as held:
        raise KeyError
    with pytest.raises(RuntimeError, match="this hold has ended"):
        held.read("w/a.md")
    with pytest.raises(RuntimeError, match="this hold has ended"):
        held.write("w/a.md", "two\n", version)
    storage.write("w/a.md", "three\n", version)
    assert (root / "a.md").read_bytes() == b"three\n"


def test_two_names_for_one_file_do_not_change_the_order(storage, root, monkeypatch):
    """As with letter case on a Mac, where `realpath` keeps each spelling."""
    (root / "b.md").write_bytes(b"b\n")
    (root / "c.md").write_bytes(b"c\n")
    try:
        os.link(root / "b.md", root / "a.md")
        os.link(root / "b.md", root / "d.md")
    except OSError:
        pytest.skip("there are no hard links here")
    real = local.locked
    order: list[int] = []

    def record(file, **kwargs):
        order.append(os.fstat(file.fileno()).st_ino)
        return real(file, **kwargs)

    monkeypatch.setattr(local, "locked", record)
    for keys in (("w/a.md", "w/c.md"), ("w/c.md", "w/d.md")):
        with storage.hold(*keys):
            pass
    assert order[:2] == order[2:]
