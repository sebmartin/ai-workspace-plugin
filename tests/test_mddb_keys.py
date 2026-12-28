"""Keys: one spelling per path, and none that leads out of its workspace."""

from pathlib import Path

import pytest
from mddb import Code, Refused, keys
from mddb.keys import Workspaces


@pytest.fixture
def places(root: Path) -> Workspaces:
    return Workspaces({"w": root}, links=("linked",))


def _folder(path: Path) -> Path:
    path.mkdir(parents=True)
    return path


def test_every_code_is_its_own_name():
    assert [code.value for code in Code] == [code.name for code in Code]
    assert len(Code) == 12


def test_a_refusal_reads_as_its_code_and_message():
    assert str(Refused(Code.STALE)) == "STALE"
    assert str(Refused(Code.OUTSIDE, "w/x")) == "OUTSIDE: w/x"


@pytest.mark.parametrize("key", ["w/a/b.md", "w//a/./b.md", "/w/a/b.md", "w/a/b.md/"])
def test_spellings_of_one_path_are_one_key(places, key):
    assert places.normalise(key) == "w/a/b.md"


@pytest.mark.parametrize(
    "key", ["", "other/a.md", "w/../x", "w/a/../b.md", "../w/a.md", "w/a\0.md"]
)
def test_keys_that_lead_out_are_refused(places, refused, key):
    with refused("OUTSIDE"):
        places.path(key)


@pytest.mark.parametrize("key", ["w/a\\..\\b", "w/C:/x", "w/a.md:stream", "w/a./b", "w/.. /x"])
def test_windows_path_forms_are_refused_on_windows_only(places, refused, monkeypatch, key):
    monkeypatch.setattr(keys, "_WINDOWS", False)
    # `normalise` only, so that real Windows path rules don't apply here.
    places.normalise(key)
    monkeypatch.setattr(keys, "_WINDOWS", True)
    with refused("OUTSIDE"):
        places.path(key)


def test_a_symlink_leading_outside_is_refused(places, refused, symlink, root, tmp_path):
    symlink(root / "out", _folder(tmp_path / "elsewhere"))
    _folder(root / "sub")
    # A different target from any top-level link, which would make it acceptable.
    symlink(root / "sub" / "linked", _folder(tmp_path / "another"))
    for key in ("w/out/a.md", "w/out", "w/sub/linked/a.md"):
        with refused("OUTSIDE"):
            places.path(key)


def test_a_symlink_loop_cannot_hide_a_way_out(places, refused, symlink, root, tmp_path):
    symlink(root / "out", _folder(tmp_path / "elsewhere"))
    symlink(root / "a", "a/../out")
    with refused("OUTSIDE"):
        places.path("w/a/f")


def test_a_symlink_staying_inside_works(places, symlink, root):
    symlink(root / "alias", _folder(root / "real"))
    assert places.path("w/alias/a.md") == (root / "real" / "a.md").resolve()


def test_linked_folders_and_a_linked_workspace_work(symlink, root, tmp_path):
    elsewhere = _folder(tmp_path / "elsewhere")
    symlink(root / "linked", elsewhere)
    _folder(root / "inside")
    _folder(elsewhere / "inside")
    symlink(tmp_path / "v", _folder(tmp_path / "target"))
    places = Workspaces({"w": root, "v": tmp_path / "v"}, links=("linked",))

    assert places.path("w/linked/a.md") == elsewhere.resolve() / "a.md"
    assert places.path("v/a.md") == (tmp_path / "target").resolve() / "a.md"
    for base in (root, root / "linked", elsewhere, tmp_path / "v", tmp_path / "target"):
        assert places.is_base(base), base
    assert not places.is_base(root / "inside")
    assert not places.is_base(elsewhere / "inside")


@pytest.mark.parametrize(
    ("key", "expected"),
    [("w/linked", True), ("w/other", False), ("w/sub/linked", False), ("w", False)],
)
def test_only_a_top_level_folder_is_a_link(places, key, expected):
    assert places.is_link(key) is expected
