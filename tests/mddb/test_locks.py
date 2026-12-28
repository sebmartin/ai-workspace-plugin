"""One lock on one open file, by `flock` or in memory."""

import errno
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mddb import locks

LIB = Path(__file__).resolve().parent.parent.parent / "lib"


@pytest.fixture
def document(root: Path) -> Path:
    path = root / "doc.md"
    path.write_bytes(b"text\n")
    return path


def take(path: Path, *, exclusive: bool = True, timeout: float = 0.05) -> None:
    """Lock a file through an open of its own, and let go at once."""
    with open(path, "r+b") as file, locks.locked(file, exclusive=exclusive, timeout=timeout):
        pass


def test_exclusive_locks_exclude_each_other(lock_kind, document, refused):
    with (
        open(document, "r+b") as first,
        locks.locked(first, exclusive=True, timeout=0.05),
        refused("BUSY"),
    ):
        take(document)
    take(document)


def test_leaving_releases_the_lock_while_the_file_stays_open(lock_kind, document):
    with open(document, "r+b") as first:
        with locks.locked(first, exclusive=True, timeout=0.05):
            pass
        take(document)


def test_shared_locks_coexist_and_hold_back_a_writer(document, refused):
    pytest.importorskip("fcntl")
    with open(document, "r+b") as first, locks.locked(first, exclusive=False, timeout=0.05):
        take(document, exclusive=False)
        with refused("BUSY"):
            take(document)


def test_a_waiter_gets_the_lock_when_it_is_released(lock_kind, blocked, document):
    with ThreadPoolExecutor(max_workers=1) as pool:
        with open(document, "r+b") as first, locks.locked(first, exclusive=True, timeout=0.05):
            waiter = pool.submit(take, document, timeout=5)
            assert blocked.wait(5)
            assert not waiter.done()
        waiter.result(timeout=5)


def test_yields_whether_the_lock_is_on_the_file(lock_kind, document, refused):
    with (
        open(document, "r+b") as first,
        locks.locked(first, exclusive=True, timeout=0.05) as on_file,
    ):
        assert on_file is (lock_kind == "flock")
        first.close()
        if on_file:
            take(document)  # closing the file released it
        else:
            with refused("BUSY"):
                take(document)
    take(document)


def test_other_flock_errors_are_raised(document, monkeypatch):
    fcntl = pytest.importorskip("fcntl")

    def flock(*args: object) -> None:
        raise OSError(errno.EIO, "disk trouble")

    monkeypatch.setattr(fcntl, "flock", flock)
    with pytest.raises(OSError) as info:
        take(document)
    assert info.value.errno == errno.EIO


def test_imports_without_fcntl():
    code = 'import sys; sys.modules["fcntl"] = None; import mddb.locks; print(mddb.locks.fcntl)'
    result = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": str(LIB)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "None"
