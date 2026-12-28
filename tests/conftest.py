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
