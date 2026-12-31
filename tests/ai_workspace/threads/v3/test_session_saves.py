"""Saving a session: its file, its row and the README."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from ai_workspace.threads.v3 import Saved, ThreadRefused, add_todo, save_session

NAME = "./sessions/20261231-2352-login.md"


def save(thread, **changes) -> Saved:
    """Save the session `login` from the README as it is now."""
    if "readme_version" not in changes:
        changes["readme_version"] = thread.storage.read(thread.key("README.md")).version
    arguments = {
        "slug": "login",
        "title": "Login",
        "summary": "s",
        "keywords": "k",
        "body": "one",
        "recently": ["did"],
        "up_next": ["do"],
        "now": datetime(2026, 12, 31, 23, 52),
    }
    return save_session(thread, **(arguments | changes))


def test_the_first_save(thread, folder, writes):
    saved = save(thread)
    assert saved.path == NAME
    assert (folder / saved.path).read_text() == (
        '---\ntitle: "Login"\ndate: 2026-12-31\nsummary: "s"\nkeywords: "k"\n---\n\none\n')
    row = "| S1 | [Login](./sessions/20261231-2352-login.md) | 2026-12-31 |"
    assert row in (folder / "sessions-index.md").read_text()
    assert writes == ["sessions/20261231-2352-login.md", "sessions-index.md", "README.md"]
    assert not saved.fields_lost


def test_a_second_save_updates_the_same_file_after_midnight(thread, folder):
    first = save(thread)
    second = save(
        thread, path=first.path, version=first.version, body="one two", title="Login page",
        now=datetime(2027, 1, 1, 0, 0),
    )
    assert second.path == first.path and len(list((folder / "sessions").iterdir())) == 1
    text = (folder / first.path).read_text()
    assert "date: 2026-12-31" in text and text.endswith("\none two\n")
    assert second.entry.row.title == "Login page" and second.entry.row.label == "S1"
    assert "**Last Session**: 2027-01-01" in (folder / "README.md").read_text()


def test_a_save_that_would_replace_a_log_is_refused(thread, refused):
    first = save(thread)
    with refused("EXISTS") as info:
        save(thread)
    assert info.value.details["path"] == first.path
    with refused("EXISTS"):
        save(thread, version=first.version)
    with refused("EXISTS"):
        save(thread, path=first.path)
    with refused("STALE") as info:
        save(thread, path=first.path, version="old")
    assert info.value.details["files"] == [first.path]


def test_an_old_readme_version(thread, folder, refused):
    with refused("STALE") as info:
        save(thread, readme_version="old")
    assert info.value.details["files"] == ["README.md"]
    assert not (folder / "sessions").exists()


def test_both_versions_old(thread, refused):
    first = save(thread)
    with refused("STALE") as info:
        save(thread, path=first.path, version="old", readme_version="old")
    assert info.value.details["files"] == ["README.md", first.path]


def test_a_file_that_changes_before_it_is_written(thread, folder, put, monkeypatch, refused):
    from mddb.local import _Commands

    first = save(thread)
    original = _Commands.write

    def changed_first(docs, key, *args, **kwargs):
        put(first.path, "another\n")
        return original(docs, key, *args, **kwargs)

    monkeypatch.setattr(_Commands, "write", changed_first)
    readme = (folder / "README.md").read_bytes()
    with pytest.raises(ThreadRefused) as info:
        save(thread, path=first.path, version=first.version)
    assert (info.value.code, info.value.details["files"]) == ("STALE", [first.path])
    assert (folder / first.path).read_text() == "another\n"
    assert (folder / "README.md").read_bytes() == readme


def test_two_saves_at_once_from_one_readme_version(thread, folder):
    version = thread.storage.read(thread.key("README.md")).version

    def attempt(slug: str) -> str:
        try:
            save(thread, slug=slug, readme_version=version)
        except ThreadRefused as refused:
            return str(refused.code)
        return "saved"

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(attempt, ["one", "two"]))
    assert results == ["STALE", "saved"]
    assert len(list((folder / "sessions").iterdir())) == 1


def test_the_latest_of_the_day_is_named(thread, put, refused):
    put("sessions/20261231-0900-login.md", "a")
    latest = put("sessions/20261231-1000-login.md", "b")
    put("sessions/20261231-1100-old-login.md", "c")
    put("sessions/20261230-2300-login.md", "d")
    with refused("EXISTS") as info:
        save(thread)
    assert info.value.details["path"] == latest


def test_the_slug_is_made_safe_and_matched_whole(thread, put):
    put("sessions/20261231-1000-old-login.md", "c")
    assert save(thread, slug="Login").path == NAME


def test_an_update_keeps_what_it_does_not_know(thread, folder, put, seed):
    path = put(
        "sessions/20261201-0800-login.md",
        '---\ntitle: "Old"\ndate: 2026-11-30\nmood: calm\nempty:\n---\n\nold\n',
    )
    seed("sessions-index.md")
    version = thread.storage.read(thread.key(path)).version
    saved = save(thread, path=path, version=version)
    assert (folder / path).read_text() == (
        '---\ntitle: "Login"\ndate: 2026-11-30\nmood: calm\nempty:\n'
        'summary: "s"\nkeywords: "k"\n---\n\none\n')
    assert not saved.fields_lost
    assert (saved.entry.row.label, saved.entry.row.added) == ("S1", "2026-12-01")
    assert f"| S1 | [Login]({path}) | 2026-12-01 |" in (folder / "sessions-index.md").read_text()


@pytest.mark.parametrize(
    ("content", "lost"),
    [
        ("just text\n", False),
        ('---\nmood: "calm"\n---\n\nold\n', False),
        ("---\ntitle: a: b\n---\n\nold\n", True),
        ("---\n- a list\n---\n\nold\n", True),
        ("---\ntitle: never closed\n\nold\n", True),
    ],
)
def test_an_update_of_a_block_without_a_date(thread, folder, put, content, lost):
    path = put("sessions/20261201-0800-login.md", content)
    version = thread.storage.read(thread.key(path)).version
    saved = save(thread, path=path, version=version)
    text = (folder / path).read_text()
    assert saved.fields_lost is lost
    assert "date: 2026-12-01\n" in text and text.endswith("---\n\none\n")
    assert text.count("---\n") == 2 and "old" not in text


def test_the_body_and_the_line_endings(thread, folder):
    first = save(thread, body="\n  a\r\nb \n\n\n")
    assert (folder / first.path).read_bytes().endswith(b"---\n\n\n  a\nb\n")
    (folder / first.path).write_bytes(b'---\r\nmood: "calm"\r\n---\r\n\r\nold\r\n')
    version = thread.storage.read(thread.key(first.path)).version
    save(thread, path=first.path, version=version)
    written = (folder / first.path).read_bytes()
    assert written.endswith(b"---\r\n\r\none\r\n") and b'mood: "calm"\r\n' in written


def test_todos_keep_their_bytes_and_the_versions_are_current(thread, folder):
    add_todo(thread, "A todo", text="x", state="next")
    readme = folder / "README.md"
    text = readme.read_text().replace("## Todos\n", "## Todos\n\nby  hand\n")
    readme.write_text(text)
    todos = text[text.index("## Todos") : text.index("## About")]
    saved = save(thread)
    after = readme.read_text()
    assert after[after.index("## Todos") : after.index("## About")] == todos
    assert "- did" in after and "- do" in after
    assert saved.readme_version == thread.storage.read(thread.key("README.md")).version
    assert saved.version == thread.storage.read(thread.key(saved.path)).version
    again = save(thread, path=saved.path, version=saved.version,
                 readme_version=saved.readme_version)
    assert again.readme_version == saved.readme_version


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"body": " \n "}, "BODY_EMPTY"),
        ({"recently": []}, "RECENTLY_EMPTY"),
        ({"title": "a | b"}, "UNREPRESENTABLE"),
        ({"path": "./artifacts/a.md"}, "WRONG_FOLDER"),
        ({"path": "../a.md"}, "OUTSIDE_THREAD"),
        ({"path": "./sessions/none.md"}, "MISSING"),
        ({"path": "./sessions/none.md", "version": "old"}, "STALE"),
    ],
)
def test_what_is_refused(thread, refused, changes, code):
    with refused(code):
        save(thread, **changes)


@pytest.mark.parametrize("field", ["recently", "up_next"])
def test_a_status_item_that_cannot_be_stored(thread, folder, refused, field):
    readme = (folder / "README.md").read_bytes()
    index = (folder / "sessions-index.md").exists()
    with refused("UNREPRESENTABLE") as info:
        save(thread, **{field: ["a \ud800"]})
    assert info.value.details["field"] == field
    assert not (folder / "sessions").exists()
    assert (folder / "sessions-index.md").exists() is index
    assert (folder / "README.md").read_bytes() == readme


def test_a_file_that_is_not_text_is_not_replaced(thread, put, refused):
    path = put("sessions/20261231-2352-login.md", b"caf\xe9")
    version = thread.storage.read(thread.key(path)).version
    with refused("BINARY"):
        save(thread, path=path, version=version)


def test_two_status_headings(thread, folder, refused):
    readme = folder / "README.md"
    readme.write_text(readme.read_text() + "\n## Status\n")
    with refused("README_UNREADABLE"):
        save(thread)


def test_a_damaged_sessions_index(thread, folder, refused):
    (folder / "sessions-index.md").write_text("not a table\n")
    with refused("INDEX_UNREADABLE"):
        save(thread)


def test_a_thread_that_is_gone(thread, folder, refused):
    import shutil

    shutil.rmtree(folder)
    with refused("NO_SUCH_THREAD"):
        save(thread, readme_version="old")
