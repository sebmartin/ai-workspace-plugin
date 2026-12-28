"""Shared fixtures for the mddb tests."""

import errno
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "lib"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The folder of the workspace `w`."""
    folder = tmp_path / "w"
    folder.mkdir()
    return folder


@pytest.fixture
def symlink():
    """`symlink(link, target)` makes a symlink, or skips the test if it can't.

    Windows lets only elevated or Developer Mode accounts make them.
    """

    def make(link: Path, target: Path | str) -> None:
        try:
            link.symlink_to(target)
        except OSError as error:
            if getattr(error, "winerror", None) != 1314:  # privilege not held
                raise
            pytest.skip("this account can't make symlinks")

    return make


@pytest.fixture
def refused():
    """`with refused("STALE"):` asserts the block is refused with that code."""
    # Imported here so that the other tests still run if mddb can't be imported.
    from mddb import Refused

    @contextmanager
    def expect(code: str):
        with pytest.raises(Refused) as info:
            yield info
        assert info.value.code == code

    return expect


@pytest.fixture
def blocked(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set the first time any caller finds a lock taken."""
    from mddb import locks

    event = threading.Event()
    pause = locks._pause

    def report_and_pause() -> None:
        event.set()
        pause()

    monkeypatch.setattr(locks, "_pause", report_and_pause)
    return event


@pytest.fixture(params=["flock", "no_fcntl", "unsupported"])
def lock_kind(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Every way a file can be locked. Tests that must pass in all of them ask for this."""
    from mddb import locks

    kind = request.param
    if kind == "no_fcntl":
        monkeypatch.setattr(locks, "fcntl", None)
    elif locks.fcntl is None:
        pytest.skip("there is no fcntl here")
    elif kind == "unsupported":

        def flock(*args: object) -> None:
            raise OSError(errno.ENOTSUP, "flock is not supported")

        monkeypatch.setattr(locks.fcntl, "flock", flock)
    return kind


@pytest.fixture
def storage(root: Path):
    """Storage with the one workspace `w`, where `linked` may lead outside it."""
    # Imported here for the same reason as in `refused`.
    from mddb import LocalFiles

    return LocalFiles({"w": root}, links=("linked",), lock_timeout=5)
