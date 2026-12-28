"""Shared fixtures for the mddb tests."""

import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))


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
