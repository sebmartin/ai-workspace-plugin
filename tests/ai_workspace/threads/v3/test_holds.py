"""What each change holds while it writes.

A change that stops holding one of these still works on its own, so only a test
of the hold itself notices.
"""

from contextlib import contextmanager
from datetime import datetime

import pytest
from ai_workspace.catalog import archive_thread
from ai_workspace.linking import link, unlink
from ai_workspace.threads.v3 import (
    add_todo,
    bring_back,
    change_artifact,
    change_decision,
    copy_title,
    list_artifact,
    log_decision,
    move,
    order_todos,
    point_at,
    remove_row,
    rename,
    retire,
    save_session,
    set_about,
    set_todo_state,
    star_artifact,
    unstar_artifact,
)
from ai_workspace.threads.v3.layout import create
from ai_workspace.threads.v3.thread import Thread
from mddb.local import _Commands

THREADS = "workspace/threads/"


def of(name: str, *files: str) -> set[str]:
    return {f"{name}/{file}" for file in files}


TODOS = of("t", "todos-index.md", "README.md")
DECISIONS = of("t", "decisions-index.md")
ARTIFACTS = of("t", "artifacts-index.md")
SESSIONS = of("t", "sessions-index.md")
SAVE = SESSIONS | of("t", "README.md")
# A move or an archive can touch the rows of every kind.
EVERY_KIND = TODOS | DECISIONS | ARTIFACTS | SESSIONS


def save(thread, slug: str = "login") -> None:
    save_session(
        thread,
        slug=slug,
        title="Login",
        summary="s",
        keywords="k",
        body="one",
        recently=["did"],
        up_next=[],
        readme_version=thread.storage.read(thread.key("README.md")).version,
        now=datetime(2026, 12, 31, 23, 52),
    )


@pytest.fixture
def full(thread, put):
    """T1, T2, D1, A1, the starred A2 and S1, and files that no row links to."""
    titled = "---\ntitle: T\n---\n"
    add_todo(thread, "A", link=put("todos/a.md", titled), state="next")
    add_todo(thread, "B", text="x", state="next")
    log_decision(thread, "D", "s", path=put("decisions/a.md", titled))
    list_artifact(thread, put("artifacts/a.md", titled), "A")
    list_artifact(thread, put("artifacts/b.md", titled), "B")
    star_artifact(thread, "A2", "always")
    save(thread)
    for kind in ("todos", "decisions", "artifacts"):
        put(f"{kind}/new.md", titled)
    return thread


@pytest.fixture
def held_at_writes(storage, monkeypatch):
    """`held_at_writes(change)` runs it, and gives what was held at each write."""

    def run(change) -> list[set[str]]:
        held: set[str] = set()
        seen: list[set[str]] = []
        hold = storage.hold

        @contextmanager
        def recorded_hold(*keys):
            with hold(*keys) as docs:
                held.update(key.removeprefix(THREADS) for key in keys)
                try:
                    yield docs
                finally:
                    held.clear()

        def recorded(command):
            def run_command(*args, **kwargs):
                seen.append(set(held))
                return command(*args, **kwargs)

            return run_command

        monkeypatch.setattr(storage, "hold", recorded_hold)
        for name in ("write", "set_frontmatter", "move", "move_prefix"):
            monkeypatch.setattr(_Commands, name, recorded(getattr(_Commands, name)))
        change()
        monkeypatch.undo()
        return seen

    return run


def nothing(thread, put) -> None:
    pass


def retired(label: str, state: str):
    return lambda thread, put: retire(thread, label, state)


def retitled(path: str):
    return lambda thread, put: put(path, "---\ntitle: New\n---\n")


CASES = {
    "add_todo": (nothing, lambda t: add_todo(t, "C", text="x"), TODOS),
    "set_todo_state": (nothing, lambda t: set_todo_state(t, "T1", "started"), TODOS),
    "order_todos": (nothing, lambda t: order_todos(t, ["T2"], "top"), TODOS),
    "retire a todo": (nothing, lambda t: retire(t, "T1", "done"), TODOS),
    "bring back a todo": (retired("T1", "done"), lambda t: bring_back(t, "T1", "next"), TODOS),
    "rename a todo": (nothing, lambda t: rename(t, "T1", "New"), TODOS),
    "copy a todo's title": (
        retitled("todos/a.md"), lambda t: copy_title(t, "todos/a.md"), TODOS),
    "point a todo": (nothing, lambda t: point_at(t, "T1", "todos/new.md"), TODOS),
    "remove a todo": (nothing, lambda t: remove_row(t, "T1"), TODOS),
    "log_decision": (
        nothing, lambda t: log_decision(t, "E", "s", text="x", replaces=["D1"]), DECISIONS),
    "change_decision": (nothing, lambda t: change_decision(t, "D1", state="locked"), DECISIONS),
    "retire a decision": (nothing, lambda t: retire(t, "D1", "withdrawn"), DECISIONS),
    "bring back a decision": (
        retired("D1", "withdrawn"), lambda t: bring_back(t, "D1", "locked"), DECISIONS),
    "rename a decision": (nothing, lambda t: rename(t, "D1", "New"), DECISIONS),
    "list_artifact": (nothing, lambda t: list_artifact(t, "artifacts/new.md", "N"), ARTIFACTS),
    "change_artifact": (
        nothing, lambda t: change_artifact(t, "A2", read_when="never"), ARTIFACTS),
    "star_artifact": (nothing, lambda t: star_artifact(t, "A1", "now"), ARTIFACTS),
    "unstar_artifact": (nothing, lambda t: unstar_artifact(t, "A2"), ARTIFACTS),
    "retire an artifact": (nothing, lambda t: retire(t, "A2", "stale"), ARTIFACTS),
    "bring back an artifact": (
        retired("A1", "stale"), lambda t: bring_back(t, "A1"), ARTIFACTS),
    "copy an artifact's title": (
        retitled("artifacts/a.md"), lambda t: copy_title(t, "artifacts/a.md"), ARTIFACTS),
    "rename a session": (nothing, lambda t: rename(t, "S1", "New"), SESSIONS),
    "save_session": (nothing, lambda t: save(t, slug="other"), SAVE),
    "set_about": (nothing, lambda t: set_about(t, "About."), of("t", "README.md")),
    "move": (nothing, lambda t: move(t, "todos/a.md", "todos/b.md"), EVERY_KIND),
    "archive_thread": (nothing, lambda t: archive_thread(t.storage, "t"), EVERY_KIND),
}


@pytest.mark.parametrize(("before", "change", "expected"), CASES.values(), ids=CASES)
def test_a_change_holds_the_same_at_every_write(
    full, put, held_at_writes, before, change, expected
):
    before(full, put)
    seen = held_at_writes(lambda: change(full))
    assert seen
    assert seen == [expected] * len(seen)


def test_linking_and_unlinking_hold_both_readmes(storage, thread, held_at_writes):
    template = thread.storage.read(thread.key("README.md")).content
    create(Thread(storage, f"{THREADS}u"), "u", template)
    both = of("t", "README.md") | of("u", "README.md")
    for change in (
        lambda: link(storage, "t", "Child", "u"),
        lambda: unlink(storage, "t", "Child", "u"),
    ):
        assert held_at_writes(change) == [both, both]
