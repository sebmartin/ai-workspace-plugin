"""Moving and deleting documents, and moving folders."""

import errno
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mddb import Refused

BINARY = b"\x00\xff\r\nbytes"


@pytest.fixture
def windows_sharing(monkeypatch):
    """Locks in memory, and no renaming or removing of what is open, as on Windows."""
    from mddb import local, locks

    files = []

    def tracked_open(path, mode):
        files.append(open(path, mode))  # noqa: SIM115
        return files[-1]

    def refusing(call):
        def checked(source, *args, **kwargs):
            named = [Path(source), *Path(source).rglob("*")]
            for file in [file for file in files if not file.closed]:
                status = os.fstat(file.fileno())
                if any(os.path.samestat(status, os.stat(path)) for path in named):
                    raise PermissionError(errno.EACCES, "the file is open", str(source))
            return call(source, *args, **kwargs)

        return checked

    monkeypatch.setattr(locks, "fcntl", None)
    monkeypatch.setattr(local, "open", tracked_open, raising=False)
    for name in ("link", "rename", "unlink"):
        monkeypatch.setattr(os, name, refusing(getattr(os, name)))


def tree(root: Path) -> dict[str, bytes | None]:
    """Everything under `root`: each file's bytes, and None for a folder."""
    return {
        path.relative_to(root).as_posix(): None if path.is_dir() else path.read_bytes()
        for path in root.rglob("*")
    }


@pytest.mark.parametrize("data", [b"\xef\xbb\xbfone\r\ntwo", BINARY], ids=["text", "binary"])
def test_move(lock_kind, storage, root, data):
    (root / "a.md").write_bytes(data)
    version = storage.read("w/a.md").version
    written = storage.move("w/a.md", "w/new/deeper/b.md", version)
    assert tree(root) == {"new": None, "new/deeper": None, "new/deeper/b.md": data}
    assert written.version == version == storage.read("w/new/deeper/b.md").version


@pytest.mark.parametrize("to", ["w/b.md", "w/folder", "w/a.md"])
def test_move_onto_something(lock_kind, storage, root, refused, to):
    (root / "a.md").write_bytes(b"a\n")
    (root / "b.md").write_bytes(b"b\n")
    (root / "folder").mkdir()
    version = storage.read("w/a.md").version
    before = tree(root)
    with refused("EXISTS"):
        storage.move("w/a.md", to, version)
    assert tree(root) == before


def test_move_without_hard_links(storage, root, refused, monkeypatch):
    def link(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    monkeypatch.setattr(os, "link", link)
    version = storage.write("w/a.md", "a\n").version
    storage.write("w/b.md", "b\n")
    with refused("EXISTS"):
        storage.move("w/a.md", "w/b.md", version)
    assert tree(root) == {"a.md": b"a\n", "b.md": b"b\n"}
    storage.move("w/a.md", "w/c.md", version)
    assert tree(root) == {"b.md": b"b\n", "c.md": b"a\n"}


def test_a_read_during_a_move_without_hard_links(storage, root, blocked, lock_kind, monkeypatch):
    def link(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    rename = os.rename
    reading = []

    def rename_once_the_read_waits(source: Path, target: Path) -> None:
        # The new name is an empty file here, locked until the move is done.
        reading.append(pool.submit(storage.read, "w/b.md"))
        assert blocked.wait(5)
        rename(source, target)

    version = storage.write("w/a.md", "mine\n").version
    monkeypatch.setattr(os, "link", link)
    monkeypatch.setattr(os, "rename", rename_once_the_read_waits)
    with ThreadPoolExecutor() as pool:
        storage.move("w/a.md", "w/b.md", version)
        assert reading[0].result(5).content == "mine\n"


def test_delete(lock_kind, storage, root):
    version = storage.write("w/a.md", "one\n").version
    storage.delete("w/a.md", version)
    assert tree(root) == {}


@pytest.mark.parametrize("command", ["move", "delete"])
def test_a_stale_move_or_delete(storage, root, refused, command):
    old = storage.write("w/a.md", "one\n").version
    storage.write("w/a.md", "two\n", old)
    for key in ("w/a.md", "w/missing.md"):
        with refused("STALE"):
            if command == "move":
                storage.move(key, "w/new/b.md", old)
            else:
                storage.delete(key, old)
    assert tree(root) == {"a.md": b"two\n"}


def test_move_prefix(storage, root):
    (root / "d/sub").mkdir(parents=True)
    (root / "d/a.md").write_bytes(b"a\n")
    (root / "d/sub/b.bin").write_bytes(BINARY)
    storage.move_prefix("w/d", "w/new/e")
    assert tree(root) == {
        "new": None,
        "new/e": None,
        "new/e/a.md": b"a\n",
        "new/e/sub": None,
        "new/e/sub/b.bin": BINARY,
    }


@pytest.mark.parametrize(
    ("prefix", "to", "code"),
    [
        ("w/a", "w/empty", "EXISTS"),
        ("w/a", "w/doc.md", "EXISTS"),
        ("w/a", "w/a", "EXISTS"),
        ("w/missing", "w/new/b", "NOT_FOUND"),
        ("w/doc.md", "w/new/b", "NOT_FOUND"),
        ("w", "w/new/b", "OUTSIDE"),
        ("w/linked", "w/new/b", "OUTSIDE"),
    ],
)
def test_move_prefix_refusals(storage, root, refused, prefix, to, code):
    for folder in ("a", "empty", "linked"):
        (root / folder).mkdir()
    (root / "a/x.md").write_bytes(b"x\n")
    (root / "doc.md").write_bytes(b"doc\n")
    before = tree(root)
    with refused(code):
        storage.move_prefix(prefix, to)
    assert tree(root) == before


def test_a_folder_cannot_move_into_itself(storage, root):
    (root / "a").mkdir()
    with pytest.raises(ValueError, match="inside"):
        storage.move_prefix("w/a", "w/a/b/c")
    assert tree(root) == {"a": None}


def test_another_disk(storage, root, refused, monkeypatch):
    def cross_device(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EXDEV, "another disk")

    (root / "d").mkdir()
    (root / "d/a.md").write_bytes(b"a\n")
    version = storage.read("w/d/a.md").version
    before = tree(root)
    # A document is moved by a link, or by a rename on Windows.
    monkeypatch.setattr(os, "link", cross_device)
    monkeypatch.setattr(os, "rename", cross_device)
    with refused("CROSS_DEVICE"):
        storage.move("w/d/a.md", "w/new/a.md", version)
    with refused("CROSS_DEVICE"):
        storage.move_prefix("w/d", "w/new/d")
    assert tree(root) == before


@pytest.mark.parametrize("change", ["move", "delete", "move_prefix"])
def test_a_waiting_write_never_follows_the_file(storage, root, refused, blocked, lock_kind, change):
    (root / "d").mkdir()
    (root / "d/a.md").write_bytes(b"old\n")
    version = storage.read("w/d/a.md").version
    with ThreadPoolExecutor() as pool:
        with storage.hold("w/d/a.md") as held:
            waiting = pool.submit(storage.write, "w/d/a.md", "lost\n", version)
            assert blocked.wait(5)
            if change == "move":
                held.move("w/d/a.md", "w/b.md", version)
            elif change == "delete":
                held.delete("w/d/a.md", version)
            else:
                held.move_prefix("w/d", "w/e")
        with refused("STALE"):
            waiting.result(5)
    assert not (root / "d/a.md").exists()
    assert all(p.read_bytes() == b"old\n" for p in root.rglob("*.md"))


@pytest.mark.parametrize("waiter", ["write", "read", "hold"])
@pytest.mark.parametrize("change", ["move", "delete", "move_prefix"])
def test_a_waiting_caller_has_the_file_closed(
    storage, root, refused, blocked, windows_sharing, change, waiter
):
    (root / "d").mkdir()
    (root / "d/a.md").write_bytes(b"old\n")
    version = storage.read("w/d/a.md").version

    def wait() -> None:
        if waiter == "write":
            storage.write("w/d/a.md", "lost\n", version)
        elif waiter == "read":
            storage.read("w/d/a.md")
        else:
            with storage.hold("w/d/a.md"):
                pass

    with ThreadPoolExecutor() as pool:
        with storage.hold("w/d/a.md") as held:
            waiting = pool.submit(wait)
            assert blocked.wait(5)
            if change == "move":
                held.move("w/d/a.md", "w/b.md", version)
            elif change == "delete":
                held.delete("w/d/a.md", version)
            else:
                held.move_prefix("w/d", "w/e")
        with refused("NOT_FOUND" if waiter == "read" else "STALE"):
            waiting.result(5)
    assert all(p.read_bytes() == b"old\n" for p in root.rglob("*.md"))


def test_a_waiting_read_finds_the_document_now_at_its_key(storage, root, blocked, windows_sharing):
    version = storage.write("w/a.md", "old\n").version
    with ThreadPoolExecutor() as pool:
        with storage.hold("w/a.md") as held:
            waiting = pool.submit(storage.read, "w/a.md")
            assert blocked.wait(5)
            held.move("w/a.md", "w/b.md", version)
            held.write("w/a.md", "new\n")
        assert waiting.result(5).content == "new\n"


@pytest.mark.skipif(os.name == "nt", reason="a move is one rename there")
def test_a_move_that_cannot_remove_the_old_name(storage, root, monkeypatch):
    unlink = os.unlink

    def keep_the_source(path, *args, **kwargs):
        if Path(path).name == "a.md":
            raise PermissionError(errno.EACCES, "read-only folder")
        unlink(path, *args, **kwargs)

    version = storage.write("w/a.md", "a\n").version
    monkeypatch.setattr(os, "unlink", keep_the_source)
    with pytest.raises(PermissionError):
        storage.move("w/a.md", "w/new/b.md", version)
    assert tree(root) == {"a.md": b"a\n"}


@pytest.mark.skipif(os.name == "nt", reason="a move is one rename there")
@pytest.mark.parametrize("error", [errno.ENOENT, errno.EIO])
def test_a_move_that_removes_the_old_name_and_reports_a_failure(storage, root, monkeypatch, error):
    unlink = os.unlink

    def unlink_then_fail(path, *args, **kwargs):
        unlink(path, *args, **kwargs)
        if Path(path).name == "a.md":
            raise OSError(error, "the reply was lost")

    version = storage.write("w/a.md", "a\n").version
    monkeypatch.setattr(os, "unlink", unlink_then_fail)
    assert storage.move("w/a.md", "w/b.md", version).version == version
    assert tree(root) == {"b.md": b"a\n"}


@pytest.mark.parametrize("change", ["move", "delete", "move_prefix"])
def test_a_waiting_create_has_the_file_closed(
    storage, root, refused, blocked, windows_sharing, monkeypatch, change
):
    from mddb import local

    (root / "d").mkdir()
    new_document = local._new_document
    created, taken = threading.Event(), threading.Event()

    def new_then_wait(path):
        file = new_document(path)
        created.set()
        assert taken.wait(5)  # until another caller has locked the empty file
        return file

    monkeypatch.setattr(local, "_new_document", new_then_wait)
    with ThreadPoolExecutor() as pool:
        waiting = pool.submit(storage.write, "w/d/a.md", "lost\n")
        assert created.wait(5)
        with storage.hold("w/d/a.md") as held:
            taken.set()
            assert blocked.wait(5)
            version = held.read("w/d/a.md").version
            if change == "move":
                held.move("w/d/a.md", "w/b.md", version)
            elif change == "delete":
                held.delete("w/d/a.md", version)
            else:
                held.move_prefix("w/d", "w/e")
        with refused("EXISTS"):
            waiting.result(5)
    assert all(p.read_bytes() == b"" for p in root.rglob("*.md"))


def test_a_failed_create_is_removed_where_open_files_cannot_be(
    windows_sharing, storage, root, monkeypatch
):
    from mddb import local

    def full(file, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(local, "_overwrite", full)
    with pytest.raises(OSError, match="No space"):
        storage.write("w/new/a.md", "text\n")
    assert tree(root) == {}


@pytest.mark.parametrize("command", ["delete", "move", "move_prefix"])
def test_a_link_goes_or_moves_and_not_what_it_leads_to(storage, root, symlink, command):
    (root / "real").mkdir()
    (root / "real/a.md").write_bytes(b"a\n")
    name = "real" if command == "move_prefix" else "real/a.md"
    symlink(root / "link", root / name)
    if command == "delete":
        storage.delete("w/link", storage.read("w/link").version)
    elif command == "move":
        storage.move("w/link", "w/to", storage.read("w/link").version)
    else:
        storage.move_prefix("w/link", "w/to")
    assert not os.path.lexists(root / "link")
    assert os.path.islink(root / "to") == (command != "delete")
    assert (root / "real/a.md").read_bytes() == b"a\n"


@pytest.mark.parametrize("command", ["move", "move_prefix"])
def test_a_relative_link_is_not_moved_to_where_it_leads_elsewhere(storage, root, symlink, command):
    (root / "real").mkdir()
    (root / "real/a.md").write_bytes(b"a\n")
    name = "real" if command == "move_prefix" else "real/a.md"
    symlink(root / "link", name)
    before = tree(root)

    def move(to: str) -> None:
        if command == "move":
            storage.move("w/link", to, storage.read("w/link").version)
        else:
            storage.move_prefix("w/link", to)

    with pytest.raises(ValueError, match="relative link"):
        move("w/new/link")
    assert tree(root) == before

    move("w/beside")
    assert os.readlink(root / "beside") == name


def test_a_move_onto_a_link_that_leads_nowhere(storage, root, refused, symlink):
    (root / "a.md").write_bytes(b"a\n")
    symlink(root / "link.md", root / "gone.md")
    with refused("EXISTS"):
        storage.move("w/a.md", "w/link.md", storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"a\n"
    assert not (root / "gone.md").exists()


def test_a_move_without_hard_links_never_overwrites(lock_kind, storage, root, refused, monkeypatch):
    """Another caller creates the target just before the rename."""

    def no_links(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    theirs: list[str] = []
    rename = os.rename

    def create_first(source: Path, target: Path) -> None:
        try:
            storage.write("w/b.md", "theirs\n")
            theirs.append("ok")
        except Refused as error:
            theirs.append(error.code)
        rename(source, target)

    (root / "a.md").write_bytes(b"mine\n")
    version = storage.read("w/a.md").version
    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "rename", create_first)
    storage.move("w/a.md", "w/b.md", version)
    assert theirs == ["EXISTS"]
    assert tree(root) == {"b.md": b"mine\n"}


def test_a_move_without_hard_links_that_fails_leaves_no_target(storage, root, monkeypatch):
    def no_links(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    def fail(*args: object) -> None:
        raise OSError(errno.EIO, "failed")

    (root / "a.md").write_bytes(b"a\n")
    version = storage.read("w/a.md").version
    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(OSError, match="failed"):
        storage.move("w/a.md", "w/new/b.md", version)
    assert tree(root) == {"a.md": b"a\n"}


def test_a_move_without_hard_links_that_reports_a_failure_it_did(
    lock_kind, storage, root, monkeypatch
):
    """A network file system can do the rename and lose the reply."""

    def no_links(*args: object, **kwargs: object) -> None:
        raise OSError(errno.EPERM, "no hard links here")

    rename = os.rename

    def rename_then_fail(source: Path, target: Path) -> None:
        rename(source, target)
        raise OSError(errno.EIO, "no reply")

    (root / "a.md").write_bytes(b"mine\n")
    version = storage.read("w/a.md").version
    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "rename", rename_then_fail)
    with pytest.raises(OSError, match="no reply"):
        storage.move("w/a.md", "w/new/b.md", version)
    assert tree(root) == {"new": None, "new/b.md": b"mine\n"}
