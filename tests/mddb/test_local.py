"""Reading and writing documents on local files."""

import errno
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mddb import LocalFiles, Refused, local, locks

LIB = Path(__file__).resolve().parent.parent.parent / "lib"

# Reads the version, waits to be released, then writes from that version.
SCRIPT = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from mddb import LocalFiles, Refused

storage = LocalFiles({"w": Path(sys.argv[2])})
version = storage.read("w/a.md").version
print("ready", flush=True)
sys.stdin.readline()
try:
    storage.write("w/a.md", sys.argv[3], version)
    print("ok")
except Refused as refused:
    print(refused.code)
"""


def outcome(call: Callable[[], object]) -> str:
    try:
        call()
    except Refused as refused:
        return refused.code
    return "ok"


def race(root: Path, name: str, version: str | None) -> tuple[list[str], str]:
    """Two callers write `name` at once. Their outcomes, and the winner's text."""
    barrier = threading.Barrier(2)

    def write(text: str) -> str:
        storage = LocalFiles({"w": root}, lock_timeout=5)
        barrier.wait(5)
        return outcome(lambda: storage.write(f"w/{name}", text, version))

    texts = ["one\n", "two\n"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(write, texts))
    winner = texts[outcomes.index("ok")] if "ok" in outcomes else ""
    return sorted(outcomes), winner


def test_read_gives_all_or_part(storage, root):
    (root / "a.md").write_bytes(b"a\r\nb\r\nc")
    whole = storage.read("w/a.md")
    assert whole.content == "a\nb\nc"
    assert whole.total_lines == 3
    assert whole.size == 7

    middle = storage.read("w/a.md", 2, 1)
    past_the_end = storage.read("w/a.md", 9)
    assert middle.content == "b\n"
    assert past_the_end.content == ""
    assert whole.version == middle.version == past_the_end.version

    with pytest.raises(ValueError):
        storage.read("w/a.md", 0)
    with pytest.raises(ValueError):
        storage.read("w/a.md", 1, -1)


def test_read_of_a_binary_document(storage, root):
    (root / "a.bin").write_bytes(b"\0\1")
    document = storage.read("w/a.bin")
    assert document.content is None
    assert document.total_lines is None
    assert document.size == 2
    assert document.version


def test_create_then_replace(storage, root):
    created = storage.write("w/new/dir/a.md", "first\n")
    assert created.version == storage.read("w/new/dir/a.md").version
    assert created.merged is False

    storage.write("w/new/dir/a.md", "second\n", created.version)
    assert (root / "new/dir/a.md").read_bytes() == b"second\n"


def test_create_onto_an_existing_document(storage, root, refused):
    (root / "a.md").write_bytes(b"mine\n")
    (root / "folder").mkdir()
    for key in ("w/a.md", "w/a.md/b.md", "w/a.md/b/c.md", "w/folder", "w"):
        with refused("EXISTS"):
            storage.write(key, "theirs\n")
    assert (root / "a.md").read_bytes() == b"mine\n"


def test_a_create_that_windows_denies(storage, root, refused, monkeypatch):
    """Windows gives a create-only open of a folder PermissionError."""

    def denied(path, mode):
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(local, "open", denied, raising=False)
    (root / "folder").mkdir()
    for key in ("w/folder", "w"):
        with refused("EXISTS"):
            storage.write(key, "theirs\n")

    # With no folder in the way, it really is a matter of permissions.
    with pytest.raises(PermissionError):
        storage.write("w/new/a.md", "theirs\n")
    assert not (root / "new").exists()


def test_a_versioned_write_to_a_changed_or_missing_document_is_stale(storage, root, refused):
    old = storage.write("w/a.md", "one\n").version
    storage.write("w/a.md", "two\n", old)
    for key in ("w/a.md", "w/missing.md", "w/no/folder.md"):
        with refused("STALE") as info:
            storage.write(key, "three\n", old)
        assert info.value.message == ""
    assert (root / "a.md").read_bytes() == b"two\n"
    assert sorted(path.name for path in root.iterdir()) == ["a.md"]


def test_write_keeps_the_files_endings(storage, root):
    (root / "a.md").write_bytes(b"a\r\n")
    storage.write("w/a.md", "x\ny\n", storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"x\r\ny\r\n"

    storage.write("w/new.md", "x\r\n")
    assert (root / "new.md").read_bytes() == b"x\n"

    created = storage.write("w/bytes", b"\0a\r\n")
    assert (root / "bytes").read_bytes() == b"\0a\r\n"
    storage.write("w/bytes", "x\n", created.version)
    assert (root / "bytes").read_bytes() == b"x\n"


def test_a_shorter_write_leaves_no_tail(storage, root):
    version = storage.write("w/a.md", "long text\n").version
    storage.write("w/a.md", "x\n", version)
    assert (root / "a.md").read_bytes() == b"x\n"


def test_text_that_cannot_be_encoded_leaves_the_disk_alone(storage, root):
    version = storage.write("w/a.md", "old\n").version
    with pytest.raises(UnicodeEncodeError):
        storage.write("w/a.md", "\ud800", version)
    assert (root / "a.md").read_bytes() == b"old\n"

    with pytest.raises(UnicodeEncodeError):
        storage.write("w/new/b.md", "\ud800")
    assert not (root / "new").exists()


def test_a_key_that_is_not_a_regular_file(storage, root, refused):
    (root / "folder").mkdir()
    with refused("NOT_FOUND"):
        storage.read("w/folder")
    if not hasattr(os, "mkfifo"):
        pytest.skip("there are no FIFOs here")
    os.mkfifo(root / "pipe")
    with refused("NOT_FOUND"):
        storage.read("w/pipe")


def test_two_threads_from_one_version(lock_kind, storage, root):
    for number in range(20):
        name = f"{number}.md"
        version = storage.write(f"w/{name}", "start\n").version
        outcomes, winner = race(root, name, version)
        assert outcomes == ["STALE", "ok"]
        assert (root / name).read_bytes() == winner.encode()


def test_the_version_is_checked_once_the_lock_is_had(lock_kind, storage, root, refused, blocked):
    version = storage.write("w/a.md", "old\n").version
    with ThreadPoolExecutor() as pool:
        with storage.hold("w/a.md") as held:
            waiting = pool.submit(storage.write, "w/a.md", "lost\n", version)
            assert blocked.wait(5)
            held.write("w/a.md", "theirs\n", version)
        with refused("STALE"):
            waiting.result(5)
    assert (root / "a.md").read_bytes() == b"theirs\n"


# Inserts near the top of a document where no file may grow past `limit` bytes.
FULL_DISK = """
import resource
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from mddb import LocalFiles

storage = LocalFiles({"w": Path(sys.argv[2])})
version = storage.read("w/a.md").version
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
try:
    storage.insert("w/a.md", "y" * 10_000, 1, version=version)
except OSError as error:
    print(error.errno)
"""


def test_a_change_that_cannot_be_written_keeps_the_old_text(root):
    pytest.importorskip("resource")  # not on Windows
    old = b"".join(b"line %d\n" % number for number in range(2500))
    (root / "a.md").write_bytes(old)
    arguments = [str(LIB), str(root), str(len(old) + 4000)]
    ran = subprocess.run(
        [sys.executable, "-c", FULL_DISK, *arguments],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert ran.stdout == f"{errno.EFBIG}\n"
    assert (root / "a.md").read_bytes() == old


def test_two_processes_from_one_version(storage, root):
    storage.write("w/a.md", "start\n")
    texts = ["one\n", "two\n"]
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", SCRIPT, str(LIB), str(root), text],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for text in texts
    ]
    try:
        for process in processes:
            assert process.stdout is not None
            assert process.stdout.readline() == "ready\n"
        for process in processes:
            assert process.stdin is not None
            process.stdin.write("go\n")
            process.stdin.flush()
        outcomes = [process.communicate(timeout=30)[0].strip() for process in processes]
    finally:
        for process in processes:
            process.kill()
    assert sorted(outcomes) == ["STALE", "ok"]
    assert (root / "a.md").read_bytes() == texts[outcomes.index("ok")].encode()


def test_two_creates_at_once(lock_kind, root):
    for number in range(20):
        name = f"new/{number}.md"
        outcomes, winner = race(root, name, None)
        assert outcomes == ["EXISTS", "ok"]
        assert (root / name).read_bytes() == winner.encode()


@pytest.mark.parametrize("theirs", [b"theirs", None], ids=["filled", "unlinked"])
def test_a_create_that_another_caller_fills_first(theirs, storage, root, refused, monkeypatch):
    path = root / "a.md"
    real = local.locked
    calls = []

    def another_caller_first(file, **kwargs):
        if not calls:
            if theirs is None:
                path.unlink()
            else:
                path.write_bytes(theirs)
        calls.append(file)
        return real(file, **kwargs)

    monkeypatch.setattr(local, "locked", another_caller_first)
    with refused("EXISTS"):
        storage.write("w/a.md", "mine\n")
    assert (path.read_bytes() if path.exists() else None) == theirs


def test_a_read_never_sees_half_a_write(blocked, storage, monkeypatch):
    version = storage.write("w/a.md", "old\n").version
    new = "a much longer text\n" * 10
    real = local._overwrite
    halfway = threading.Event()

    def slowly(file, data):
        file.seek(0)
        file.write(data[: len(data) // 2])
        file.flush()
        halfway.set()
        assert blocked.wait(5)
        real(file, data)

    monkeypatch.setattr(local, "_overwrite", slowly)
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(storage.write, "w/a.md", new, version)
        assert halfway.wait(5)
        assert storage.read("w/a.md").content == new
        writer.result(timeout=5)


def test_a_stuck_lock_is_busy(root, refused):
    path = root / "a.md"
    path.write_bytes(b"text\n")
    storage = LocalFiles({"w": root}, lock_timeout=0.1)
    version = storage.read("w/a.md").version
    with open(path, "r+b") as file, locks.locked(file, exclusive=True, timeout=1):
        with refused("BUSY"):
            storage.read("w/a.md")
        with refused("BUSY"):
            storage.write("w/a.md", "new\n", version)
    assert path.read_bytes() == b"text\n"


@pytest.mark.parametrize("old", ["a\nb", "a\r\nb"])
def test_edit_matches_across_windows_line_endings(old, storage, root):
    (root / "a.md").write_bytes(b"a\r\nb\r\nc\r\n")
    edited = storage.edit("w/a.md", old, "x\r\ny", storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"x\r\ny\r\nc\r\n"
    assert edited.version == storage.read("w/a.md").version


def test_edit_refusals(storage, root, refused):
    old = storage.write("w/a.md", "before\n").version
    version = storage.write("w/a.md", "one two one\n", old).version
    for text, code in (("zz", "NO_MATCH"), ("", "NO_MATCH"), ("one", "NOT_UNIQUE")):
        with refused(code):
            storage.edit("w/a.md", text, "x", version)
    with refused("STALE"):
        storage.edit("w/a.md", "zz", "x", old)
    assert (root / "a.md").read_bytes() == b"one two one\n"

    storage.edit("w/a.md", "one", "1", version, replace_all=True)
    assert (root / "a.md").read_bytes() == b"1 two 1\n"


def test_edit_counts_overlapping_places(storage, root, refused):
    version = storage.write("w/a.md", "ab ab ab\n").version
    with refused("NOT_UNIQUE"):
        storage.edit("w/a.md", "ab ab", "X", version)
    assert (root / "a.md").read_bytes() == b"ab ab ab\n"


@pytest.mark.parametrize(
    ("before", "content", "at", "after"),
    [
        ("a\nb\n", "x", 1, "a\nx\nb\n"),
        ("a\n", "x\n", 0, "x\na\n"),
        ("a", "x\n", None, "a\nx\n"),
        ("a", "x\n", 1, "a\nx\n"),
        ("", "x\n", None, "x\n"),
        ("a", "", None, "a"),
    ],
)
def test_insert(before, content, at, after, storage, root):
    version = storage.write("w/a.md", before).version
    storage.insert("w/a.md", content, at, version=version)
    assert (root / "a.md").read_bytes() == after.encode()


def test_insert_keeps_the_files_endings(storage, root):
    (root / "a.md").write_bytes(b"a\r\nb\r\n")
    storage.insert("w/a.md", "x\r\ny", 1, version=storage.read("w/a.md").version)
    assert (root / "a.md").read_bytes() == b"a\r\nx\r\ny\r\nb\r\n"


@pytest.mark.parametrize("at", [2, -1])
def test_insert_out_of_range(at, storage, root, refused):
    version = storage.write("w/a.md", "a\n").version
    with refused("OUT_OF_RANGE"):
        storage.insert("w/a.md", "x\n", at, version=version)
    assert (root / "a.md").read_bytes() == b"a\n"


def test_replace_counts_and_uses_line_anchors(storage, root):
    version = storage.write("w/a.md", "a1\na2\n").version
    replaced = storage.replace("w/a.md", r"^a(\d)$", r"b\1", version)
    assert (root / "a.md").read_bytes() == b"b1\nb2\n"
    assert replaced.count == 2
    assert replaced.version == storage.read("w/a.md").version


def test_replace_refusals(storage, root, refused):
    old = storage.write("w/a.md", "before\n").version
    version = storage.write("w/a.md", "text\n", old).version
    for pattern, replacement, code in (
        ("zz", "x", "NO_MATCH"),
        ("(", "x", "BAD_PATTERN"),
        ("a{99999999999}", "x", "BAD_PATTERN"),
        ("(?a)(?u)t", "x", "BAD_PATTERN"),
        ("(" * 5000 + ")" * 5000, "x", "BAD_PATTERN"),
        ("(t)", r"\9", "BAD_PATTERN"),
        ("(t)", r"\g<nope>", "BAD_PATTERN"),
    ):
        with refused(code):
            storage.replace("w/a.md", pattern, replacement, version)
    for key in ("w/a.md", "w/missing.md"):
        with refused("STALE"):
            storage.replace(key, "zz", "x", old)
    assert (root / "a.md").read_bytes() == b"text\n"
    assert not (root / "missing.md").exists()


def test_replace_matches_before_it_locks(storage, root, refused, monkeypatch):
    version = storage.write("w/a.md", "text\n").version
    other = LocalFiles({"w": root}, lock_timeout=0.5)

    class SlowPattern:
        def subn(self, replacement: str, text: str) -> tuple[str, int]:
            other.write("w/a.md", "theirs\n", version)
            return "x", 1

    monkeypatch.setattr(local, "_compile", lambda pattern, flags: SlowPattern())
    with refused("STALE"):
        storage.replace("w/a.md", "text", "x", version)
    assert (root / "a.md").read_bytes() == b"theirs\n"


@pytest.mark.parametrize("data", [b"\0a", b"caf\xe9 a"], ids=["zero", "latin-1"])
def test_text_commands_refuse_binary(data, storage, root, refused):
    (root / "a.md").write_bytes(data)
    version = storage.read("w/a.md").version
    calls = [
        lambda: storage.edit("w/a.md", "a", "b", version),
        lambda: storage.insert("w/a.md", "b", version=version),
        lambda: storage.replace("w/a.md", "a", "b", version),
    ]
    for call in calls:
        with refused("BINARY"):
            call()
    assert (root / "a.md").read_bytes() == data


def test_a_text_file_with_doubled_carriage_returns(storage, root):
    (root / "a.md").write_bytes(b"---\r\r\nn: 1\r\r\n---\r\r\none\r\r\ntwo needle\n")
    document = storage.read("w/a.md")
    assert document.content == "---\nn: 1\n---\none\ntwo needle\n"
    assert storage.grep("needle", "w").keys == ["w/a.md"]
    assert storage.frontmatter("w/a.md").fields == {"n": 1}

    # Setting a field leaves the body alone. Writing text makes the file uniform.
    written = storage.set_frontmatter("w/a.md", {"n": 2}, document.version)
    assert (root / "a.md").read_bytes().endswith(b"---\r\r\none\r\r\ntwo needle\n")
    storage.edit("w/a.md", "one\r\r\ntwo", "1\ntwo", written.version)
    assert (root / "a.md").read_bytes() == b"---\r\nn: 2\r\n---\r\n1\r\ntwo needle\r\n"


@pytest.mark.parametrize("folder", ["threads", None], ids=["link", "workspace"])
def test_nothing_is_made_where_a_broken_link_leads(folder, root, tmp_path, symlink, refused):
    (tmp_path / "mnt").mkdir()  # an empty mount point: the drive isn't there
    if folder is None:
        root.rmdir()
        symlink(root, tmp_path / "mnt" / "w")
        keys = ["w/a.md", "w/new/a.md"]
    else:
        symlink(root / folder, tmp_path / "mnt" / "threads")
        keys = ["w/threads", "w/threads/a.md", "w/threads/new/a.md"]
    storage = LocalFiles({"w": root}, links=("threads",))
    for key in keys:
        with refused("NOT_FOUND"):
            storage.write(key, "text\n")
    assert list((tmp_path / "mnt").iterdir()) == []


@pytest.mark.parametrize("to", ["w/archive", "w/archive/t", "w/archive/new/t"])
def test_nothing_moves_to_where_a_broken_link_leads(to, root, tmp_path, symlink, refused):
    (tmp_path / "mnt").mkdir()
    symlink(root / "archive", tmp_path / "mnt" / "archive")
    (root / "t").mkdir()
    (root / "t" / "a.md").write_bytes(b"a\n")
    storage = LocalFiles({"w": root}, links=("archive",))
    version = storage.read("w/t/a.md").version
    with refused("NOT_FOUND"):
        storage.move("w/t/a.md", f"{to}/a.md", version)
    with refused("NOT_FOUND"):
        storage.move_prefix("w/t", to)
    assert (root / "t" / "a.md").read_bytes() == b"a\n"
    assert list((tmp_path / "mnt").iterdir()) == []


@pytest.mark.parametrize("call", ["write", "flush"])
def test_a_create_that_fails_leaves_nothing(call, lock_kind, storage, root, monkeypatch):
    def full(file, data):
        if call == "flush":
            file.write(data[:1])
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(local, "_overwrite", full)
        with pytest.raises(OSError, match="No space"):
            storage.write("w/new/a.md", "text\n")
    assert list(root.iterdir()) == []
    storage.write("w/new/a.md", "text\n")
