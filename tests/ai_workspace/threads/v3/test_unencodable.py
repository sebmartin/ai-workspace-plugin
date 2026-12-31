"""Text that UTF-8 can't encode is refused before anything is written."""

from datetime import datetime

import pytest
from ai_workspace.catalog import create_thread
from ai_workspace.threads.v3 import (
    add_todo,
    log_decision,
    save_session,
    set_about,
)

# Half of an escaped emoji, which a JSON escape can give.
BAD = "a \ud800"


@pytest.mark.parametrize(
    ("change", "field"),
    [
        (lambda thread: add_todo(thread, BAD, text="x"), "title"),
        (lambda thread: add_todo(thread, "A", text=BAD), "text"),
        (lambda thread: add_todo(thread, "A", link=f"todos/{BAD}.md", text="x"), "link"),
        (lambda thread: log_decision(thread, "A", BAD, text="x"), "summary"),
        (lambda thread: log_decision(thread, "A", "s", text=BAD), "text"),
        (lambda thread: set_about(thread, BAD), "about"),
    ],
)
def test_a_change_is_refused_whole(thread, refused, change, field):
    with refused("UNREPRESENTABLE") as info:
        change(thread)
    assert info.value.details["field"] == field


@pytest.mark.parametrize("field", ["title", "summary", "keywords", "body"])
def test_a_save_is_refused_whole(thread, refused, field):
    arguments = {"slug": "s", "title": "T", "summary": "s", "keywords": "k", "body": "b"}
    version = thread.storage.read(thread.key("README.md")).version
    with refused("UNREPRESENTABLE") as info:
        save_session(
            thread,
            **(arguments | {field: BAD}),
            recently=["did"],
            up_next=[],
            readme_version=version,
            now=datetime(2026, 12, 31, 23, 52),
        )
    assert info.value.details["field"] == field


def test_a_thread_is_not_half_created(storage, workspace, refused):
    with refused("UNREPRESENTABLE") as info:
        create_thread(storage, "x", BAD)
    assert info.value.details["field"] == "about"
    assert not (workspace / "threads" / "x").exists()
