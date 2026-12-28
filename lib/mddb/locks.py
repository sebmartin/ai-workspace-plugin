"""One lock on one open file, by `flock` or in memory.

The lock is in memory where there is no `fcntl` or the file system doesn't
support `flock`. It then holds back this process only, not other processes.
Where there is no `fcntl`, the lock can be taken before the file is opened.

`lockf` is not used: its locks belong to the process, so they don't hold back
one thread from another.
"""

import errno
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import BinaryIO

from mddb.interface import Code, Refused

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

Identity = tuple[int, int]

_UNSUPPORTED = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.ENOLCK}

# Shared by the whole process and never emptied.
_memory: dict[Identity, threading.Lock] = {}


def identity(file: BinaryIO) -> Identity:
    """What tells one file from another, whatever name it was opened by."""
    status = os.fstat(file.fileno())
    return status.st_dev, status.st_ino


@contextmanager
def locked(file: BinaryIO, *, exclusive: bool, timeout: float) -> Iterator[bool]:
    """Hold a lock on `file`, waiting up to `timeout` seconds before `BUSY`.

    Yields True when the lock is on `file` itself, so closing `file` would
    release it, and False when the lock is in memory and `file` may be closed.
    A lock in memory is exclusive whatever `exclusive` says.
    """
    memory = _acquire(file, exclusive, timeout)
    try:
        yield memory is None
    finally:
        if memory is not None:
            memory.release()
        elif sys.platform != "win32" and fcntl is not None and not file.closed:
            fcntl.flock(file, fcntl.LOCK_UN)


def in_memory() -> bool:
    """Whether every lock is in memory, and so needs no open file."""
    return fcntl is None


@contextmanager
def locked_unopened(file: Identity, *, timeout: float) -> Iterator[None]:
    """Hold the lock in memory on a file that the caller has not opened yet.

    Only for where `in_memory` is true. `BUSY` after `timeout` seconds.
    """
    memory = _memory.setdefault(file, threading.Lock())
    deadline = time.monotonic() + timeout
    while not memory.acquire(blocking=False):
        _pause()
        if time.monotonic() >= deadline:
            raise Refused(Code.BUSY)
    try:
        yield
    finally:
        memory.release()


def _acquire(file: BinaryIO, exclusive: bool, timeout: float) -> "threading.Lock | None":
    """Wait for the lock. Returns the lock taken in memory, or None for `flock`."""
    deadline = time.monotonic() + timeout
    memory = None if fcntl is not None else _memory_lock(file)
    while True:
        # Pyright checks `sys.platform`, not `fcntl`, to skip this on Windows.
        if sys.platform != "win32" and fcntl is not None and memory is None:
            kind = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
            try:
                fcntl.flock(file, kind | fcntl.LOCK_NB)
                return None
            except BlockingIOError:
                pass
            except OSError as error:
                if error.errno not in _UNSUPPORTED:
                    raise
                memory = _memory_lock(file)
                continue
        elif memory is not None and memory.acquire(blocking=False):
            return memory
        _pause()
        if time.monotonic() >= deadline:
            raise Refused(Code.BUSY)


def _memory_lock(file: BinaryIO) -> threading.Lock:
    return _memory.setdefault(identity(file), threading.Lock())


def _pause() -> None:
    time.sleep(0.01)
