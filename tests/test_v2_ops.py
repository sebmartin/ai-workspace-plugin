"""Schema 2 write tools: one line per call, always re-rendered, refused on schema 1."""

import inspect
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))
sys.path.insert(0, str(Path(__file__).parent.parent / "skills" / "threads" / "scripts"))

from ai_workspace.text import split_frontmatter
from ai_workspace.threads import marker
from ai_workspace.threads.v2 import index as idx
from ai_workspace.threads.v2 import stars
from mcp_server import (
    add_todo,
    index_directory,
    index_file,
    list_todos,
    log_decision,
    order_todos,
    retire_artifact,
    retire_decision,
    retire_todo,
    save_session,
    set_about,
    set_todo_state,
    star_artifact,
    unstar_artifact,
)


def _only_id(thread_dir, kind):
    """Read the id back from the index rather than parsing a prose message."""
    return idx.read(thread_dir, kind)[-1].id


def _four_todos(ws):
    """A, B, C, D in the list, by title."""
    ids = {}
    for title in ("A", "B", "C", "D"):
        ids[title] = json.loads(add_todo(ws, "t", title, "./s.md", place="end"))["id"]
    return ids


def _reply(out):
    """Tool replies are JSON now; tests read the field they care about."""
    return json.loads(out)


@pytest.fixture(autouse=True)
def _isolated_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_WORKSPACE_CONFIG_DIR", str(tmp_path / "_config"))


def _thread(tmp_path, name="t", schema=2, stubs=True):
    d = tmp_path / "threads" / name
    for sub in ("sessions", "decisions", "artifacts", "attachments", "todos"):
        (d / sub).mkdir(parents=True)
    (d / "README.md").write_text(
        "# Thread: t\n\n**Started**: 2026-01-01\n\n## Status\n\nx\n\n"
        "## Todos\n\n- None\n\n## About\n\ny\n"
    )
    # A todo's link must name a file that exists, so the throwaway links the
    # todo tests pass are real files here.
    # A todo's link has to name a file that exists, so the throwaway links the
    # todo tests pass are real files. Opt out where a test counts what is in a
    # directory, since a stub would be one more entry than it expects.
    if stubs:
        for stub in ("s.md", "x.md", "sessions/s.md", "sessions/20260101-s.md",
                     "todos/a.md", "todos/b.md", "todos/x.md"):
            (d / stub).write_text("stub\n")
    if schema == 2:
        marker.write(d, 2)
    return d


class TestRefusalOnSchema1:
    def test_every_write_tool_refuses(self, tmp_path):
        _thread(tmp_path, "old", schema=1)
        ws = str(tmp_path)
        calls = [
            add_todo(ws, "old", "t", "./x.md"),
            retire_todo(ws, "old", "i", "done"),
            set_todo_state(ws, "old", "i", "parked"),
            order_todos(ws, "old", ["i"]),
            list_todos(ws, "old", ["next"]),
            log_decision(ws, "old", "t", "s", "b"),
            retire_decision(ws, "old", "i", "superseded"),
            index_file(ws, "old", "./artifacts/x.md"),
            retire_artifact(ws, "old", "i", "stale"),
            save_session(ws, "old", "s", "s", "k", "# S\n", ["a"], []),
            set_about(ws, "old", "x"),
            star_artifact(ws, "old", "i", "x"),
            unstar_artifact(ws, "old", "i"),
        ]
        assert all("NEEDS_MIGRATION" in c for c in calls), calls

    def test_refusal_does_not_touch_the_readme(self, tmp_path):
        d = _thread(tmp_path, "old", schema=1)
        before = (d / "README.md").read_text()
        add_todo(str(tmp_path), "old", "t", "./x.md")
        assert (d / "README.md").read_text() == before
        assert not idx.index_path(d, "todos").exists()



class TestTodos:
    def test_add_requires_a_title(self, tmp_path):
        """Stripped to nothing, it renders an empty link label."""
        d = _thread(tmp_path)
        out = _reply(add_todo(str(tmp_path), "t", "   ", "./s.md"))
        assert out["error"] == "TITLE_REQUIRED"
        assert idx.read(d, "todos") == []

    @pytest.mark.parametrize("link", [
        "/Volumes/workspace/threads/t/s.md",
        "../other/s.md",
        "./../other/s.md",
        "//example.com/s.md",
        "~/src/s.md",
        "file:///Volumes/workspace/threads/t/s.md",
        "threads/t/s.md",
        "s.md",
    ])
    def test_a_link_that_resolves_on_one_machine_only_is_refused(self, tmp_path, link):
        """Three readers resolve a stored link as `thread_dir / link`, so a link
        has to say which of two things it is: a `./` path under the thread, or
        an http(s) URL. Every link here either names one machine's filesystem
        or resolves under the thread to nothing, and a bare relative path is
        refused rather than guessed at, since `threads/t/s.md` and `s.md` look
        the same to a parser and mean different things to whoever wrote them.
        """
        d = _thread(tmp_path)
        assert _reply(add_todo(str(tmp_path), "t", "A", link))["error"] == "OUTSIDE_THREAD"
        assert idx.read(d, "todos") == []

    def test_an_external_url_is_a_valid_todo_link(self, tmp_path):
        """A todo tracked in an external system links its item there.

        The scheme is matched without regard to case, because a capital is what
        a person pastes and the accepted set is closed either way. Whether that
        URL is the right one is judgement the skill holds; this is the shape.
        """
        d = _thread(tmp_path)
        urls = [
            "https://example.com/owner/repo/issues/16",
            "http://example.com/x",
            "HTTPS://example.com/i/1",
        ]
        for url in urls:
            assert "error" not in _reply(add_todo(str(tmp_path), "t", "T", url))
        assert [e.link for e in idx.read(d, "todos")] == urls[::-1]

    def test_a_link_is_tested_as_it_will_be_stored(self, tmp_path):
        """Surrounding space is not the difference between a link and a refusal.

        The entry has always been written from `link.strip()`, so testing the
        raw string refused a link the next line would have stored intact.
        """
        d = _thread(tmp_path)
        assert "error" not in _reply(add_todo(str(tmp_path), "t", "A", "  ./todos/x.md\n"))
        assert [e.link for e in idx.read(d, "todos")] == ["./todos/x.md"]

    def test_a_link_of_only_space_is_a_missing_link(self, tmp_path):
        d = _thread(tmp_path)
        assert _reply(add_todo(str(tmp_path), "t", "A", "   "))["error"] == "LINK_REQUIRED"
        assert idx.read(d, "todos") == []

    def test_add_requires_a_link(self, tmp_path):
        _thread(tmp_path)
        assert _reply(add_todo(str(tmp_path), "t", "Email the contractor", ""))["error"] == "LINK_REQUIRED"

    def test_an_added_todo_reaches_todos(self, tmp_path):
        """The window needed a second call nothing told the agent to make, so a
        todo the user asked for never showed up."""
        d = _thread(tmp_path)
        add_todo(str(tmp_path), "t", "Prep the coding round", "./sessions/20260101-s.md",
                 state="next")
        assert "Prep the coding round" in (d / "README.md").read_text()

    def test_a_title_that_cannot_be_read_back_is_refused(self, tmp_path):
        """A `]` ends the title field, so the line written is one the index
        cannot parse: it reported success and vanished on the next write."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "Fix [bug] in parser", "./sessions/s.md"))
        assert out["error"] == "UNREPRESENTABLE"
        assert out["detail"] == "title cannot be read back from a line"
        assert idx.read(d, "todos") == []

    def test_a_link_that_cannot_be_read_back_is_refused(self, tmp_path):
        """An ordinary Wikipedia URL ends the link field."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "Read the spec", "https://en.wikipedia.org/wiki/Merge_(SQL)"))
        assert out["error"] == "UNREPRESENTABLE"
        assert out["detail"] == "link cannot be read back from a line"
        assert idx.read(d, "todos") == []

    def test_a_newline_in_a_title_is_refused(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "Two\nlines", "./s.md"))
        assert out["error"] == "UNREPRESENTABLE"
        assert idx.read(d, "todos") == []

    def test_no_line_the_index_cannot_parse_is_ever_written(self, tmp_path):
        """The invariant the refusal exists to keep: a refused write leaves no
        line behind, so what is in the file is what reads back."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Fix [the] parser", "./sessions/s.md")
        add_todo(ws, "t", "Fix (bug) in the parser", "./sessions/s.md")
        written = [ln for ln in idx.index_path(d, "todos").read_text().splitlines() if ln]
        assert len(written) == len(idx.read(d, "todos")) == 1
        assert idx.read(d, "todos")[0].title == "Fix (bug) in the parser"

    def test_retiring_takes_it_out_of_todos(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Chase the permit", "./s.md", state="next")
        todo_id = _only_id(d, "todos")
        assert "Chase the permit" in (d / "README.md").read_text()
        retire_todo(ws, "t", todo_id, "done")
        assert "Chase the permit" not in (d / "README.md").read_text()

    def test_park_and_unpark(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Well driller", "./s.md"); todo_id = _only_id(d, "todos")
        set_todo_state(ws, "t", todo_id, "parked")
        assert idx.read(d, "todos")[0].state == "parked"
        set_todo_state(ws, "t", todo_id, "backlog")
        assert idx.read(d, "todos")[0].state == "backlog"

    def test_parking_takes_it_out_of_todos(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Call the surveyor", "./s.md", state="next")
        todo_id = _only_id(d, "todos")
        assert "Call the surveyor" in (d / "README.md").read_text()
        set_todo_state(ws, "t", todo_id, "parked")
        assert "Call the surveyor" not in (d / "README.md").read_text()
        set_todo_state(ws, "t", todo_id, "next")
        assert "Call the surveyor" in (d / "README.md").read_text()

    def test_place_top_names_no_todo(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="top")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_place_top_is_read_at_write_time(self, tmp_path):
        """So a caller holding a list from hours ago, or holding none, still
        lands above everything."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        order_todos(ws, "t", [ids["D"]])
        add_todo(ws, "t", "E", "./s.md", place="top")
        assert [e.title for e in idx.read(d, "todos")] == ["E", "D", "A", "B", "C"]

    def test_place_end_puts_it_at_the_end_of_the_backlog(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="end")
        assert [e.title for e in idx.read(d, "todos")] == ["A", "B"]
        add_todo(ws, "t", "C", "./s.md")
        assert [e.title for e in idx.read(d, "todos")] == ["C", "A", "B"]

    def test_place_before_an_anchor(self, tmp_path):
        """Breaking up the current task: the new piece comes first."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Ship the release", "./s.md")
        anchor = _only_id(d, "todos")
        add_todo(ws, "t", "Write the notes", "./s.md", place=f"before:{anchor}")
        assert [e.title for e in idx.read(d, "todos")] == ["Write the notes", "Ship the release"]

    def test_place_after_an_anchor(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "Ship the release", "./s.md")
        anchor = _only_id(d, "todos")
        add_todo(ws, "t", "Tag it", "./s.md")
        add_todo(ws, "t", "Announce it", "./s.md", place=f"after:{anchor}")
        assert [e.title for e in idx.read(d, "todos")] == [
            "Tag it", "Ship the release", "Announce it"]

    def test_spaces_around_the_colon_do_not_change_the_place(self, tmp_path):
        """A space after a colon is what anyone writes, and reading the anchor
        with it attached refuses as a missing todo rather than a spacing slip."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        a = _only_id(d, "todos")
        add_todo(ws, "t", "B", "./s.md", place=f"before : {a}")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_a_padded_position_is_still_that_position(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="  top  ")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_a_position_takes_no_anchor(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "A", "./s.md", place="top:20260101-a"))
        assert out["error"] == "PLACE_UNKNOWN"
        assert idx.read(d, "todos") == []

    def test_a_place_that_is_not_one_of_the_four_forms_is_refused(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "B", "./s.md", place="above:20260101-a"))
        assert out["error"] == "PLACE_UNKNOWN" and out["detail"] == "above:20260101-a"
        assert out["allowed"] == ["top", "end", "before:<id>", "after:<id>"]
        assert idx.read(d, "todos") == []

    def test_an_anchor_that_is_not_in_the_list_is_refused(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        out = _reply(add_todo(ws, "t", "B", "./s.md", place="after:20260101-nope"))
        assert out["error"] == "NO_SUCH_ENTRY" and out["detail"] == "20260101-nope"
        # The form was fine, so listing the forms would point at the wrong fix.
        assert "allowed" not in out
        assert idx.read(d, "todos") == []

    def test_a_place_that_was_asked_for_beats_the_default_landing(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        a = _only_id(d, "todos")
        add_todo(ws, "t", "B", "./s.md", place=f"after:{a}")
        assert [e.title for e in idx.read(d, "todos")] == ["A", "B"]

    def test_unparking_puts_it_at_the_end(self, tmp_path):
        """Parked means for later, so it comes back behind what is current."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        a = _only_id(d, "todos")
        add_todo(ws, "t", "B", "./s.md")
        set_todo_state(ws, "t", a, "parked")
        set_todo_state(ws, "t", a, "backlog")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_a_blank_place_means_the_default(self, tmp_path):
        """What the tool passes when the model leaves the argument out."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_order_todos_promotes_to_the_top_by_default(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = [_reply(add_todo(ws, "t", title, "./s.md"))["id"]
               for title in ("A", "B", "C", "D")]
        assert _reply(order_todos(ws, "t", [ids[2], ids[0]]))["ordered"] == 2
        # New todos go to the top, so the list was D, C, B, A before this.
        assert [e.title for e in idx.read(d, "todos")] == ["C", "A", "D", "B"]

    def test_order_todos_can_send_them_to_the_end(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        order_todos(ws, "t", [ids["A"]], place="end")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "C", "D", "A"]

    def test_order_todos_before_an_anchor(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        out = _reply(order_todos(ws, "t", [ids["D"]], place=f"before:{ids['B']}"))
        assert out["ordered"] == 1
        assert [e.title for e in idx.read(d, "todos")] == ["A", "D", "B", "C"]

    def test_order_todos_after_an_anchor(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        order_todos(ws, "t", [ids["D"]], place=f"after:{ids['A']}")
        assert [e.title for e in idx.read(d, "todos")] == ["A", "D", "B", "C"]

    def test_the_anchor_does_not_shift_under_what_moves_past_it(self, tmp_path):
        """Locating it in the original list puts the move one place out whenever
        something above the anchor is one of the things moving."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        order_todos(ws, "t", [ids["A"]], place=f"after:{ids['C']}")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "C", "A", "D"]

    def test_several_todos_move_together_in_the_order_given(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        order_todos(ws, "t", [ids["D"], ids["B"]], place=f"after:{ids['A']}")
        assert [e.title for e in idx.read(d, "todos")] == ["A", "D", "B", "C"]

    def test_order_todos_refuses_a_place_it_cannot_read(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        out = _reply(order_todos(ws, "t", [ids["D"]], place="beneath:" + ids["A"]))
        assert out["error"] == "PLACE_UNKNOWN"
        assert [e.title for e in idx.read(d, "todos")] == ["A", "B", "C", "D"]

    def test_order_todos_refuses_an_unknown_anchor(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        out = _reply(order_todos(ws, "t", [ids["D"]], place="after:20260101-nope"))
        assert out["error"] == "NO_SUCH_ENTRY" and out["detail"] == "20260101-nope"
        assert [e.title for e in idx.read(d, "todos")] == ["A", "B", "C", "D"]

    def test_order_todos_refuses_an_anchor_it_is_also_moving(self, tmp_path):
        """Its position is what is being decided, so it cannot also fix one."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = _four_todos(ws)
        out = _reply(order_todos(ws, "t", [ids["D"], ids["B"]], place=f"before:{ids['B']}"))
        assert out["error"] == "ANCHOR_IS_MOVING" and out["detail"] == ids["B"]
        assert [e.title for e in idx.read(d, "todos")] == ["A", "B", "C", "D"]

    def test_order_todos_refuses_an_unknown_id(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        a = _only_id(d, "todos")
        out = _reply(order_todos(ws, "t", [a, "20260101-nope"]))
        assert out["error"] == "NO_SUCH_ENTRY" and "20260101-nope" in out["detail"]
        assert [e.title for e in idx.read(d, "todos")] == ["A"]

    def test_order_todos_refuses_a_repeated_id(self, tmp_path):
        """Silently de-duplicating would reorder the list differently from what
        was asked, and quietly."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        a = _only_id(d, "todos")
        assert _reply(order_todos(ws, "t", [a, a]))["error"] == "DUPLICATE_ID"

    def test_place_is_not_case_sensitive(self, tmp_path):
        """A model produces a capital as readily as the space the parser
        already forgives."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="TOP")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_a_place_of_only_spaces_is_the_default(self, tmp_path):
        """`""` and `" "` both mean the argument was left out."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        add_todo(ws, "t", "B", "./s.md", place="   ")
        assert [e.title for e in idx.read(d, "todos")] == ["B", "A"]

    def test_retiring_refuses_with_a_code_like_every_other_todo_tool(self, tmp_path):
        """A caller parsing the documented contract throws on a bare sentence."""
        _thread(tmp_path)
        ws = str(tmp_path)
        a = json.loads(add_todo(ws, "t", "A", "./s.md"))["id"]
        bad_state = _reply(retire_todo(ws, "t", a, "started"))
        assert bad_state["error"] == "STATE_UNKNOWN"
        assert bad_state["allowed"] == ["done", "dropped"]
        assert _reply(retire_todo(ws, "t", "20260101-nope", "done"))["error"] == "NO_SUCH_ENTRY"

    def test_ordering_nothing_is_refused(self, tmp_path):
        """An empty list is a caller that built one by mistake, and reporting
        success touches both files for no change."""
        _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md")
        assert _reply(order_todos(ws, "t", []))["error"] == "IDS_REQUIRED"

    def test_bad_state_is_rejected(self, tmp_path):
        _thread(tmp_path)
        assert _reply(add_todo(str(tmp_path), "t", "A", "./s.md", "banana"))["error"] == "STATE_UNKNOWN"


    def test_a_todo_whose_file_was_never_written_is_refused(self, tmp_path):
        """Write the file, then add the todo.

        An entry pointing at nothing renders into Todos and the migration
        audit reports it as dangling, and `index_file` already refuses the same
        situation. It was mostly unreachable while the usual link was an
        existing session; it is the normal path now that the file is.
        """
        d = _thread(tmp_path, stubs=False)
        out = _reply(add_todo(str(tmp_path), "t", "A", "./todos/20260101-nope.md"))
        assert out["error"] == "MISSING"
        assert out["detail"] == "./todos/20260101-nope.md"
        assert idx.read(d, "todos") == []

    def test_an_external_link_is_added_without_a_file_behind_it(self, tmp_path):
        """A tracker item is the record and there is no local file to check."""
        d = _thread(tmp_path, stubs=False)
        out = _reply(add_todo(str(tmp_path), "t", "A",
                              "https://example.com/owner/repo/issues/1"))
        assert "error" not in out
        assert len(idx.read(d, "todos")) == 1

    def test_retiring_a_todo_updates_the_state_in_its_own_file(self, tmp_path):
        """So a todo found by grep says what it is, as a decision already does.

        Retiring used to touch only the index, so a finished todo's file read
        `state: active` for good. That was survivable while a todo file was the
        exception and is not now that it is the normal case.
        """
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\nstate: active\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        retire_todo(str(tmp_path), "t", todo_id, "done")
        assert "state: done" in f.read_text()
        assert "state: active" not in f.read_text()

    def test_parking_a_todo_updates_the_state_in_its_own_file(self, tmp_path):
        """Retirement is not the only door.

        The template advertises every state in the file, so a parked todo that
        reads `state: active` on disk while the index says `parked` is the same
        drift the sync exists to stop, reached through `set_todo_state`.
        """
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\nstate: active\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        set_todo_state(str(tmp_path), "t", todo_id, "parked")
        assert "state: parked" in f.read_text()
        set_todo_state(str(tmp_path), "t", todo_id, "backlog")
        assert "state: backlog" in f.read_text()

    def test_a_file_the_sync_cannot_update_is_named_in_the_reply(self, tmp_path):
        """A file holding no recognised `state:` line disagrees with the index
        afterwards, and nothing else would say so. Three outcomes used to be
        one silent `None`: a write, an external link with no file, and no match
        at all.
        """
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        out = _reply(retire_todo(str(tmp_path), "t", todo_id, "done"))
        assert out["file_unchanged"] == "./todos/20260101-x.md"
        retired = idx.find(idx.read(d, "todos", retired=True), todo_id)
        assert retired is not None and retired.state == "done"

    def test_a_file_the_sync_did_update_says_nothing(self, tmp_path):
        """The key is a deviation, so it is absent on the ordinary path."""
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\nstate: active\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        assert "file_unchanged" not in _reply(
            retire_todo(str(tmp_path), "t", todo_id, "done"))

    def test_a_body_line_that_looks_like_the_field_is_left_alone(self, tmp_path):
        """The frontmatter is set as a field, so the body is never searched.

        A whole-file text replace rewrote a line inside a fenced block and
        reported success, leaving the frontmatter with no state at all.
        """
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text(
            "---\ntitle: Document the template\n---\n\n"
            "```yaml\nstate: active\n```\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        out = _reply(retire_todo(str(tmp_path), "t", todo_id, "done"))
        assert out["file_unchanged"] == "./todos/20260101-x.md"
        assert "state: active" in f.read_text()

    def test_the_rest_of_the_frontmatter_survives_the_write(self, tmp_path):
        """Key order and quoting are kept, so a state change is a one-line
        diff rather than a reordered block."""
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text('---\ntitle: Pick X\nstate: active\n'
                     'summary: "Chose X: it is simplest."\n---\n\n# Pick X\n')
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        retire_todo(str(tmp_path), "t", todo_id, "done")
        got = f.read_text()
        assert "state: done" in got
        assert got.index("title:") < got.index("state:") < got.index("summary:")
        assert '"Chose X: it is simplest."' in got
        assert got.rstrip().endswith("# Pick X")

    def test_an_unrecognised_value_in_the_file_is_still_replaced(self, tmp_path):
        """The old code matched the field *and* a known value, so a file
        holding anything else was skipped."""
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\nstate: whatever\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        assert "file_unchanged" not in _reply(
            retire_todo(str(tmp_path), "t", todo_id, "done"))
        assert "state: done" in f.read_text()

    def test_frontmatter_that_does_not_parse_is_reported_not_raised(self, tmp_path):
        """The two YAML parsers raise from unrelated hierarchies.

        This reads through ruamel while `split_frontmatter` reads through
        PyYAML, so catching only PyYAML's let a `ScannerError` out of the tool
        instead of a reply. An unquoted value containing ": " is the fault the
        skill already calls the common one.
        """
        d = _thread(tmp_path)
        f = d / "todos" / "20260101-x.md"
        f.write_text("---\ntitle: X\nstate: active\n"
                     "summary: Chose X: it is simplest\n---\n\n# X\n")
        todo_id = _reply(add_todo(str(tmp_path), "t", "X", "./todos/20260101-x.md"))["id"]
        out = _reply(retire_todo(str(tmp_path), "t", todo_id, "done"))
        assert out["file_unchanged"] == "./todos/20260101-x.md"
        assert "state: active" in f.read_text()
        retired = idx.find(idx.read(d, "todos", retired=True), todo_id)
        assert retired is not None and retired.state == "done"

    def test_retiring_a_todo_tracked_elsewhere_writes_no_file(self, tmp_path):
        """An external link names no file, so the sync has nothing to open."""
        _thread(tmp_path, stubs=False)
        todo_id = _reply(add_todo(str(tmp_path), "t", "X",
                                  "https://example.com/i/1"))["id"]
        assert "error" not in _reply(retire_todo(str(tmp_path), "t", todo_id, "done"))


def _titles(d, state):
    return [e.title for e in idx.read(d, "todos") if e.state == state]


def _add(ws, title, **kw):
    out = _reply(add_todo(ws, "t", title, "./s.md", **kw))
    return out["id"]


class TestTiers:
    def test_a_new_todo_lands_at_the_top_of_the_backlog(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        _add(ws, "A")
        out = _reply(add_todo(ws, "t", "B", "./s.md"))
        assert "id" in out
        assert _titles(d, "backlog") == ["B", "A"]

    def test_a_new_next_or_started_todo_lands_at_the_end_of_its_tier(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        for t in ("N1", "N2"):
            _add(ws, t, state="next")
        for t in ("S1", "S2"):
            _add(ws, t, state="started")
        assert _titles(d, "next") == ["N1", "N2"]
        assert _titles(d, "started") == ["S1", "S2"]

    def test_a_new_parked_todo_lands_at_the_top_of_parked(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        for t in ("P1", "P2"):
            _add(ws, t, state="parked")
        assert _titles(d, "parked") == ["P2", "P1"]

    def test_place_resolves_within_the_tier_of_state(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        n1 = _add(ws, "N1", state="next")
        _add(ws, "N2", state="next")
        _add(ws, "X")
        _add(ws, "N0", state="next", place="top")
        assert _titles(d, "next") == ["N0", "N1", "N2"]
        assert _titles(d, "backlog") == ["X"]
        _add(ws, "N3", state="next", place=f"after:{n1}")
        assert _titles(d, "next") == ["N0", "N1", "N3", "N2"]

    def test_an_anchor_in_another_tier_is_refused(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        x = _add(ws, "X")
        before = idx.index_path(d, "todos").read_bytes()
        out = _reply(add_todo(ws, "t", "N", "./s.md", state="next", place=f"after:{x}"))
        assert out == {"error": "ANCHOR_IN_OTHER_TIER", "detail": x, "tier": "backlog"}
        assert idx.index_path(d, "todos").read_bytes() == before

    def test_several_todos_can_be_started_at_once(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        ids = {t: _add(ws, t, place="end") for t in ("A", "B", "C")}
        set_todo_state(ws, "t", ids["B"], "started")
        set_todo_state(ws, "t", ids["C"], "started")
        assert _titles(d, "started") == ["B", "C"]
        assert _titles(d, "backlog") == ["A"]

    def test_promoting_lands_at_the_bottom_of_the_new_tier(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        n1 = _add(ws, "N1", state="next")
        _add(ws, "N2", state="next")
        x = _add(ws, "X")
        set_todo_state(ws, "t", x, "next")
        assert _titles(d, "next") == ["N1", "N2", "X"]
        _add(ws, "S1", state="started")
        set_todo_state(ws, "t", n1, "started")
        assert _titles(d, "started") == ["S1", "N1"]

    def test_demoting_lands_at_the_top_of_the_new_tier(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        _add(ws, "S1", state="started")
        s2 = _add(ws, "S2", state="started")
        n1 = _add(ws, "N1", state="next")
        _add(ws, "P1", state="parked")
        set_todo_state(ws, "t", s2, "next")
        assert _titles(d, "next") == ["S2", "N1"]
        assert _titles(d, "started") == ["S1"]
        set_todo_state(ws, "t", n1, "parked")
        assert _titles(d, "parked") == ["N1", "P1"]

    def test_unparking_to_backlog_lands_last_in_backlog(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        _add(ws, "B2")
        _add(ws, "B1")
        p = _add(ws, "P", state="parked")
        set_todo_state(ws, "t", p, "backlog")
        assert _titles(d, "backlog") == ["B1", "B2", "P"]

    def test_skipping_a_tier_follows_the_same_rule(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        s1 = _add(ws, "S1", state="started")
        x = _add(ws, "X")
        set_todo_state(ws, "t", x, "started")
        assert _titles(d, "started") == ["S1", "X"]
        set_todo_state(ws, "t", s1, "parked")
        assert _titles(d, "parked")[0] == "S1"

    def test_setting_the_state_it_already_has_moves_nothing(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        s1 = _add(ws, "S1", state="started")
        _add(ws, "S2", state="started")
        before = idx.index_path(d, "todos").read_bytes()
        set_todo_state(ws, "t", s1, "started")
        assert _titles(d, "started") == ["S1", "S2"]
        assert idx.index_path(d, "todos").read_bytes() == before

    def test_active_is_no_longer_a_state(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        want = {"error": "STATE_UNKNOWN", "detail": "active",
                "allowed": ["started", "next", "backlog", "parked"]}
        x = _add(ws, "X")
        assert _reply(set_todo_state(ws, "t", x, "active")) == want
        assert _reply(add_todo(ws, "t", "Y", "./s.md", state="active")) == want

    def test_a_state_change_syncs_the_file_state_line(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        (d / "todos" / "a.md").write_text("---\nstate: backlog\n---\nbody\n")
        out = _reply(add_todo(ws, "t", "A", "./todos/a.md"))
        set_todo_state(ws, "t", out["id"], "next")
        assert split_frontmatter((d / "todos" / "a.md").read_text())[0]["state"] == "next"


class TestNextSignals:
    def test_the_add_that_takes_next_past_five_carries_the_count(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        for n in range(5):
            assert "next" not in _reply(add_todo(ws, "t", f"T{n}", "./s.md", state="next"))
        assert _reply(add_todo(ws, "t", "T5", "./s.md", state="next"))["next"] == 6

    def test_changes_past_it_are_quiet(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        for n in range(6):
            add_todo(ws, "t", f"T{n}", "./s.md", state="next")
        assert "next" not in _reply(add_todo(ws, "t", "T6", "./s.md", state="next"))

    def test_backlog_and_parked_never_count(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        for state in ("backlog", "parked"):
            for n in range(6):
                out = _reply(add_todo(ws, "t", f"{state}{n}", "./s.md", state=state))
                assert "next" not in out

    def test_a_promotion_that_crosses_says_so(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        for n in range(5):
            _add(ws, f"N{n}", state="next")
        x = _add(ws, "X")
        assert _reply(set_todo_state(ws, "t", x, "next"))["next"] == 6

    def test_an_anchored_order_that_crosses_says_so(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        n = [_add(ws, f"N{i}", state="next") for i in range(5)]
        x = _add(ws, "X")
        assert _reply(order_todos(ws, "t", [x], f"after:{n[-1]}"))["next"] == 6

    def test_emptying_next_says_so(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        b = _add(ws, "B")
        n = _add(ws, "N", state="next")
        assert _reply(retire_todo(ws, "t", n, "done"))["next_empty"] is True
        n = _add(ws, "N2", state="next")
        assert _reply(set_todo_state(ws, "t", n, "backlog"))["next_empty"] is True
        n = _add(ws, "N3", state="next")
        assert _reply(order_todos(ws, "t", [n], f"before:{b}"))["next_empty"] is True

    def test_starting_the_last_next_todo_is_quiet(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        _add(ws, "B")
        n = _add(ws, "N", state="next")
        assert "next_empty" not in _reply(set_todo_state(ws, "t", n, "started"))
        s = _add(ws, "S", state="started")
        n = _add(ws, "N2", state="next")
        assert "next_empty" not in _reply(order_todos(ws, "t", [n], f"after:{s}"))

    def test_emptying_next_with_an_empty_backlog_is_quiet(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        _add(ws, "P", state="parked")
        n = _add(ws, "N", state="next")
        assert "next_empty" not in _reply(retire_todo(ws, "t", n, "done"))
        n = _add(ws, "N2", state="next")
        assert "next_empty" not in _reply(set_todo_state(ws, "t", n, "parked"))

    def test_a_change_with_next_already_empty_is_quiet(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        a = _add(ws, "A")
        b = _add(ws, "B")
        assert "next_empty" not in _reply(set_todo_state(ws, "t", a, "parked"))
        assert "next_empty" not in _reply(retire_todo(ws, "t", b, "done"))

    def test_a_no_op_state_change_is_quiet(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        n = [_add(ws, f"N{i}", state="next") for i in range(6)]
        out = _reply(set_todo_state(ws, "t", n[0], "next"))
        assert "next" not in out and "next_empty" not in out


class TestOrderAcrossTiers:
    def _setup(self, tmp_path):
        return _thread(tmp_path), str(tmp_path)

    def _add_linked(self, d, ws, name, state, text=None):
        (d / "todos" / f"{name}.md").write_text(
            text or f"---\nstate: {state}\n---\nbody\n")
        out = _reply(add_todo(ws, "t", name.upper(), f"./todos/{name}.md", state=state))
        return out["id"]

    def test_an_anchor_promotes_todos_into_its_tier(self, tmp_path):
        d, ws = self._setup(tmp_path)
        n1 = _add(ws, "N1", state="next")
        x = self._add_linked(d, ws, "x", "backlog")
        y = self._add_linked(d, ws, "y", "backlog")
        assert _reply(order_todos(ws, "t", [y, x], f"after:{n1}")) == {"ordered": 2}
        assert _titles(d, "next") == ["N1", "Y", "X"]
        assert _titles(d, "backlog") == []
        for name in ("x", "y"):
            text = (d / "todos" / f"{name}.md").read_text()
            assert split_frontmatter(text)[0]["state"] == "next"

    def test_an_anchor_demotes_todos_into_its_tier(self, tmp_path):
        d, ws = self._setup(tmp_path)
        _add(ws, "N1", state="next")
        n2 = _add(ws, "N2", state="next")
        x = _add(ws, "X")
        assert _reply(order_todos(ws, "t", [n2], f"before:{x}"))["ordered"] == 1
        assert _titles(d, "backlog") == ["N2", "X"]
        assert _titles(d, "next") == ["N1"]

    def test_an_anchor_in_the_same_tier_reorders_without_a_state_change(self, tmp_path):
        d, ws = self._setup(tmp_path)
        n1 = _add(ws, "N1", state="next")
        _add(ws, "N2", state="next")
        n3 = self._add_linked(d, ws, "n3", "next")
        before = (d / "todos" / "n3.md").read_bytes()
        assert _reply(order_todos(ws, "t", [n3], f"before:{n1}")) == {"ordered": 1}
        assert _titles(d, "next") == ["N3", "N1", "N2"]
        assert (d / "todos" / "n3.md").read_bytes() == before

    def test_top_and_end_stay_within_the_tier(self, tmp_path):
        d, ws = self._setup(tmp_path)
        _add(ws, "N1", state="next")
        _add(ws, "N2", state="next")
        n3 = _add(ws, "N3", state="next")
        _add(ws, "X")
        order_todos(ws, "t", [n3])
        assert _titles(d, "next") == ["N3", "N1", "N2"]
        assert _titles(d, "backlog") == ["X"]
        order_todos(ws, "t", [n3], "end")
        assert _titles(d, "next") == ["N1", "N2", "N3"]

    def test_top_or_end_refuses_todos_from_different_tiers(self, tmp_path):
        d, ws = self._setup(tmp_path)
        n1 = _add(ws, "N1", state="next")
        x = _add(ws, "X")
        before = idx.index_path(d, "todos").read_bytes()
        for place in ("top", "end", ""):
            out = _reply(order_todos(ws, "t", [n1, x], place))
            assert out["error"] == "TIERS_DIFFER"
            assert out["detail"] == f"{n1}:next, {x}:backlog"
        assert idx.index_path(d, "todos").read_bytes() == before

    def test_a_moved_file_the_sync_cannot_update_is_named(self, tmp_path):
        d, ws = self._setup(tmp_path)
        n1 = _add(ws, "N1", state="next")
        x = self._add_linked(d, ws, "x", "backlog", text="---\ntitle: X\n---\nbody\n")
        out = _reply(order_todos(ws, "t", [x], f"after:{n1}"))
        assert out["ordered"] == 1
        assert out["file_unchanged"] == ["./todos/x.md"]

class TestListTodos:
    FOUR = ("started", "next", "backlog", "parked")

    def _five(self, ws):
        ids = {}
        for title, state in (("S", "started"), ("N1", "next"), ("N2", "next"),
                             ("B", "backlog"), ("P", "parked")):
            ids[title] = _reply(add_todo(ws, "t", title, "./s.md", state=state))["id"]
        return ids

    def test_lists_the_requested_states_in_file_order(self, tmp_path):
        _thread(tmp_path)
        ws = str(tmp_path)
        ids = self._five(ws)
        out = _reply(list_todos(ws, "t", ["backlog", "next"]))
        assert [t["title"] for t in out["todos"]] == ["N1", "N2", "B"]
        assert out["todos"][0] == {"id": ids["N1"], "state": "next",
                                   "title": "N1", "link": "./s.md"}

    def test_a_retired_state_is_refused(self, tmp_path):
        _thread(tmp_path)
        out = _reply(list_todos(str(tmp_path), "t", ["done"]))
        assert out == {"error": "STATE_UNKNOWN", "detail": "done",
                       "allowed": list(self.FOUR)}

    def test_active_is_refused(self, tmp_path):
        _thread(tmp_path)
        out = _reply(list_todos(str(tmp_path), "t", ["next", "active"]))
        assert out["error"] == "STATE_UNKNOWN"
        assert out["detail"] == "active"

    def test_no_states_is_refused(self, tmp_path):
        _thread(tmp_path)
        assert _reply(list_todos(str(tmp_path), "t", [])) == {"error": "STATES_REQUIRED"}

    def test_a_damaged_index_is_refused(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        add_todo(ws, "t", "A", "./s.md", state="next")
        with idx.index_path(d, "todos").open("a") as f:
            f.write("junk\n")
        assert _reply(list_todos(ws, "t", ["next"]))["error"] == "INDEX_UNREADABLE"

    def test_listing_writes_nothing(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        self._five(ws)
        before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
        list_todos(ws, "t", list(self.FOUR))
        assert {p: p.read_bytes() for p in d.rglob("*") if p.is_file()} == before


class TestDecisions:
    def test_file_and_index_entry_are_written(self, tmp_path):
        d = _thread(tmp_path)
        log_decision(str(tmp_path), "t", "Use Iceberg",
                           "Chose Iceberg for table format.", "# Body\n", "locked")
        did = _only_id(d, "decisions")
        assert (d / "decisions" / f"{did}.md").exists()
        entries = idx.read(d, "decisions")
        assert entries[0].id == did and entries[0].state == "locked"

    def test_summary_lives_only_in_the_file(self, tmp_path):
        d = _thread(tmp_path)
        log_decision(str(tmp_path), "t", "Use Iceberg", "Chose Iceberg.", "b", "locked")
        assert "Chose Iceberg." not in idx.index_path(d, "decisions").read_text()
        assert "Chose Iceberg." in next((d / "decisions").glob("*.md")).read_text()

    def test_supersedes_retires_the_old_one(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        log_decision(ws, "t", "Use Parquet", "Chose Parquet.", "b", "locked"); old = _only_id(d, "decisions")
        log_decision(ws, "t", "Use Iceberg", "Chose Iceberg.", "b", "locked", [old])
        live = idx.read(d, "decisions")
        gone = idx.read(d, "decisions", retired=True)
        assert [e.id for e in live] == [e.id for e in live if e.id != old]
        assert gone[0].id == old and gone[0].state == "superseded"

    def test_retire_updates_the_file_state_too(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        log_decision(ws, "t", "X", "Chose X.", "b", "locked"); did = _only_id(d, "decisions")
        retire_decision(ws, "t", did, "withdrawn")
        assert "state: withdrawn" in (d / "decisions" / f"{did}.md").read_text()

    def test_a_decision_file_with_no_state_is_the_file_s_fault(self, tmp_path):
        """Two faults, two codes. A caller passing a bad state gets
        `STATE_UNKNOWN` and changes its call; a file declaring one gets
        `FILE_STATE_UNKNOWN` and has to be edited. An absent key leaves
        `detail` empty, which is why the code has to carry the difference.
        """
        d = _thread(tmp_path)
        (d / "decisions" / "20260101-x.md").write_text("---\ntitle: X\n---\nx\n")
        out = _reply(index_file(str(tmp_path), "t", "./decisions/20260101-x.md"))
        assert out["error"] == "FILE_STATE_UNKNOWN"
        assert out["detail"] == ""

    def test_bad_state_rejected(self, tmp_path):
        _thread(tmp_path)
        assert _reply(log_decision(
            str(tmp_path), "t", "T", "s", "b", "locked-ish"))["error"] == "STATE_UNKNOWN"


    @pytest.mark.parametrize("summary", [
        "Chose piles: soil ruled out footings",
        "[unresolved] pending the survey",
        'Kept the "temporary" name',
        r"Path is C:\notes\x",
    ])
    def test_a_summary_that_is_not_bare_yaml_reads_back(self, tmp_path, summary):
        """The reader refuses invalid frontmatter, so the writer must emit none.

        Every one of these was written unquoted once and came back as an
        unparseable file, which cost the decision its title and state too.
        """
        from ai_workspace.text import split_frontmatter

        d = _thread(tmp_path)
        log_decision(str(tmp_path), "t", "T", summary, "body", "locked")
        path = next((d / "decisions").glob("*.md"))
        fields, _ = split_frontmatter(path.read_text(), path)
        assert fields["summary"] == summary


class TestArtifacts:
    def _artifact(self, d, name="20260101-notes.md"):
        (d / "artifacts").mkdir(parents=True, exist_ok=True)
        (d / "artifacts" / name).write_text("# notes\n")
        return f"./artifacts/{name}"

    def test_index_and_retire(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        index_file(ws, "t", self._artifact(d)); aid = _only_id(d, "artifacts")
        entries = idx.read(d, "artifacts")
        assert entries[0].state == "current"
        retire_artifact(ws, "t", aid, "stale")
        live = idx.read(d, "artifacts")
        gone = idx.read(d, "artifacts", retired=True)
        assert live == [] and gone[0].state == "stale"

    def test_the_id_is_the_filename(self, tmp_path):
        """The claim ids.py makes about itself, which a made-up title broke."""
        d = _thread(tmp_path)
        index_file(str(tmp_path), "t", self._artifact(d))
        assert _only_id(d, "artifacts") == "20260101-notes"

    def test_a_description_is_carried_and_an_absent_one_is_not_invented(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        index_file(ws, "t", self._artifact(d), "What the auth flow does")
        index_file(ws, "t", self._artifact(d, "20260102-other.md"))
        entries = idx.read(d, "artifacts")
        assert [e.description for e in entries] == ["What the auth flow does", ""]

    def test_a_directory_is_one_artifact(self, tmp_path):
        """`audit` treats a subdirectory as a single artifact, so indexing must too."""
        d = _thread(tmp_path)
        shots = d / "artifacts" / "20260401-site-photos"
        shots.mkdir(parents=True)
        (shots / "a.png").write_bytes(b"x")
        out = index_file(str(tmp_path), "t", "./artifacts/20260401-site-photos", "from the visit")
        assert "20260401-site-photos" in out
        entry = idx.read(d, "artifacts")[0]
        assert entry.id == "20260401-site-photos"
        assert entry.description == "from the visit"

    def test_a_link_that_resolves_to_nothing_is_refused(self, tmp_path):
        """The boundary: this indexes, it never authors."""
        _thread(tmp_path)
        out = index_file(str(tmp_path), "t", "./artifacts/never-written.md")
        assert _reply(out)["error"] == "MISSING"

    def test_traversal_is_refused(self, tmp_path):
        _thread(tmp_path)
        for link in ("../../etc/passwd", "/etc/passwd", "./artifacts/../../x.md"):
            assert _reply(index_file(str(tmp_path), "t", link))["error"] == "OUTSIDE_THREAD", link

    def test_indexing_the_same_file_twice_amends_rather_than_duplicates(self, tmp_path):
        """It used to mint a second id and report success for both, which left
        two entries on one file and no way to correct a description."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        link = self._artifact(d)
        first = _reply(index_file(ws, "t", link, "The first description."))
        second = _reply(index_file(ws, "t", link, "Shorter."))
        assert first["id"] == second["id"] == "20260101-notes"
        entries = idx.read(d, "artifacts")
        assert len(entries) == 1
        assert entries[0].description == "Shorter."

    def test_re_indexing_without_a_description_keeps_the_one_there(self, tmp_path):
        """Empty means "not given" at this boundary, the way body does. Wiping
        it would make correcting anything else destroy the sentence."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        link = self._artifact(d)
        index_file(ws, "t", link, "What the auth flow does")
        index_file(ws, "t", link)
        assert idx.read(d, "artifacts")[0].description == "What the auth flow does"

    def test_a_retired_artifact_is_not_indexed_a_second_time(self, tmp_path):
        """Retired is still indexed. Minting again would put one file in two
        indexes under two ids, and only one of them would ever be retired."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        link = self._artifact(d)
        index_file(ws, "t", link)
        retire_artifact(ws, "t", "20260101-notes", "stale")
        assert _reply(index_file(ws, "t", link))["id"] == "20260101-notes"
        assert idx.read(d, "artifacts") == []
        assert len(idx.read(d, "artifacts", retired=True)) == 1

    def test_a_description_past_the_cap_is_refused(self, tmp_path):
        """Refused rather than cut. A sentence truncated at 200 characters reads
        as whole, so nobody learns and nobody can tell."""
        d = _thread(tmp_path)
        out = _reply(index_file(str(tmp_path), "t", self._artifact(d), "x" * 201))
        assert out["error"] == "DESCRIPTION_TOO_LONG"
        assert out["detail"] == "200"
        assert idx.read(d, "artifacts") == []

    def test_the_refusal_leaves_the_previous_description_intact(self, tmp_path):
        """The guard runs before anything mutates, so a rejected amendment is
        not half-applied."""
        d = _thread(tmp_path)
        ws = str(tmp_path)
        link = self._artifact(d)
        index_file(ws, "t", link, "A short one.")
        index_file(ws, "t", link, "y" * 400)
        assert idx.read(d, "artifacts")[0].description == "A short one."

    def test_an_unreadable_amendment_restores_the_description_it_replaced(self, tmp_path):
        """A different branch from the one above. The cap is checked before the
        entry is touched; this one mutates the live entry, tests it, and puts
        the old value back, so the restore is the only thing standing between a
        rejected amendment and an index line that cannot be read.
        """
        d = _thread(tmp_path)
        ws = str(tmp_path)
        link = self._artifact(d)
        index_file(ws, "t", link, "A short one.")
        before = idx.index_path(d, "artifacts").read_bytes()
        out = _reply(index_file(ws, "t", link, "one\ntwo"))
        assert out["error"] == "UNREPRESENTABLE" and "description" in out["detail"]
        assert idx.read(d, "artifacts")[0].description == "A short one."
        assert idx.index_path(d, "artifacts").read_bytes() == before


class TestIndexDirectory:
    def test_a_filename_an_index_line_cannot_hold_is_refused(self, tmp_path):
        """For an indexed file the link comes from the filename, so the
        realistic breaker is a name a screenshot tool produced. Every other
        UNREPRESENTABLE test drives it from caller prose, which leaves the
        guard on the filename path with no test naming it.
        """
        d = self._thread_with(tmp_path, "artifacts", ["20260101-fine.md"])
        (d / "artifacts" / "20260101-Screenshot (1).md").write_text("x\n")
        out = _reply(index_file(str(tmp_path), "t",
                                "./artifacts/20260101-Screenshot (1).md", "A shot."))
        assert out["error"] == "UNREPRESENTABLE" and "link" in out["detail"]
        assert idx.read(d, "artifacts") == []

    def test_the_sweep_skips_that_file_and_indexes_its_neighbour(self, tmp_path):
        d = self._thread_with(tmp_path, "artifacts", ["20260101-fine.md"])
        (d / "artifacts" / "20260101-Screenshot (1).md").write_text("x\n")
        out = _reply(index_directory(str(tmp_path), "t", "./artifacts"))
        assert [e.id for e in idx.read(d, "artifacts")] == ["20260101-fine"]
        assert "20260101-Screenshot (1).md" in json.dumps(out)

    def _thread_with(self, tmp_path, kind, names):
        d = _thread(tmp_path, stubs=False)
        (d / kind).mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / kind / n).write_text("---\nstate: locked\n---\nx\n")
        return d

    def test_indexes_a_whole_directory_in_one_call(self, tmp_path):
        """Sixty-six sessions was sixty-six round trips before this."""
        d = self._thread_with(tmp_path, "sessions",
                              [f"202601{i:02d}-s{i}.md" for i in range(1, 13)])
        # nothing to report when every file went in
        assert _reply(index_directory(str(tmp_path), "t", "./sessions")) == {}
        assert len(idx.read(d, "sessions")) == 12

    def test_the_readme_is_rendered_once_not_per_file(self, tmp_path):
        d = self._thread_with(tmp_path, "sessions", ["20260101-a.md", "20260102-b.md"])
        before = (d / "README.md").stat().st_mtime_ns
        index_directory(str(tmp_path), "t", "./sessions")
        assert (d / "README.md").stat().st_mtime_ns != before

    def test_a_hundred_files_all_fine_reports_nothing(self, tmp_path):
        """No news is good news: the caller asked for the directory, so silence
        is the answer that it got it."""
        d = self._thread_with(tmp_path, "sessions",
                              [f"2026{(i % 12) + 1:02d}{(i % 28) + 1:02d}-s{i}.md"
                               for i in range(100)])
        out = index_directory(str(tmp_path), "t", "./sessions")
        assert out == "{}"
        assert len(idx.read(d, "sessions")) == 100

    def test_only_the_failures_come_back(self, tmp_path):
        d = self._thread_with(tmp_path, "decisions",
                              [f"202608{(i % 28) + 1:02d}-ok-{i}.md" for i in range(95)])
        for i in range(5):
            (d / "decisions" / f"202607{i + 1:02d}-bad-{i}.md").write_text(
                "---\nstate: decided\n---\nx\n")
        out = index_directory(str(tmp_path), "t", "./decisions")
        assert set(_reply(out)) == {"refused"}
        assert len(_reply(out)["refused"]["FILE_STATE_UNKNOWN"]) == 5
        assert len(out) < 200, len(out)
        assert len(idx.read(d, "decisions")) == 95

    def test_running_it_twice_adds_nothing(self, tmp_path):
        d = self._thread_with(tmp_path, "sessions", ["20260101-a.md"])
        index_directory(str(tmp_path), "t", "./sessions")
        assert _reply(index_directory(str(tmp_path), "t", "./sessions")) == {}
        assert len(idx.read(d, "sessions")) == 1

    def test_a_refusal_reports_and_does_not_stop_the_rest(self, tmp_path):
        """A migrated thread full of v1 states is the reason this matters."""
        d = self._thread_with(tmp_path, "decisions", ["20260101-good.md"])
        (d / "decisions" / "20260102-old.md").write_text("---\nstate: decided\n---\nx\n")
        r = _reply(index_directory(str(tmp_path), "t", "./decisions"))
        assert r == {"refused": {"FILE_STATE_UNKNOWN": ["20260102-old.md"]}}
        assert [e.id for e in idx.read(d, "decisions")] == ["20260101-good"]

        (d / "decisions" / "20260102-old.md").write_text("---\nstate: locked\n---\nx\n")
        index_directory(str(tmp_path), "t", "./decisions")
        assert len(idx.read(d, "decisions")) == 2

    def test_refusals_are_grouped_by_cause(self, tmp_path):
        """Per-file detail made a report of twenty-four broken decisions
        10,463 characters, nine tenths of it one sentence repeated."""
        d = _thread(tmp_path, stubs=False)
        (d / "decisions").mkdir(parents=True, exist_ok=True)
        for i in range(24):
            (d / "decisions" / f"202602{i + 1:02d}-broken-{i}.md").write_text(
                f"---\nstate: locked\nsummary: Lot {i}: subdivides.\n---\nx\n")
        for i in range(3):
            (d / "decisions" / f"202603{i + 1:02d}-old-{i}.md").write_text(
                "---\nstate: decided\n---\nx\n")
        out = index_directory(str(tmp_path), "t", "./decisions")

        # one key per cause however many files share it, and every file named
        r = _reply(out)
        assert set(r) == {"refused"}
        assert len(r["refused"]["FRONTMATTER_UNPARSEABLE"]) == 24
        assert len(r["refused"]["FILE_STATE_UNKNOWN"]) == 3
        assert len(out) < 900, len(out)

    def test_one_file_still_gets_the_whole_message(self, tmp_path):
        """The batch names the files; index_file is where the detail lives."""
        d = _thread(tmp_path, stubs=False)
        (d / "decisions").mkdir(parents=True, exist_ok=True)
        (d / "decisions" / "20260201-x.md").write_text(
            "---\nstate: locked\nsummary: Lot: subdivides.\n---\nx\n")
        out = index_file(str(tmp_path), "t", "./decisions/20260201-x.md")
        assert _reply(out)["error"] == "FRONTMATTER_UNPARSEABLE" and "line 3" in _reply(out)["detail"]

    def test_undated_entries_are_named_rather_than_buried(self, tmp_path):
        self._thread_with(tmp_path, "artifacts", ["orphan.md", "20260101-a.md"])
        assert _reply(index_directory(str(tmp_path), "t", "./artifacts"))["undated"] == ["orphan"]

    def test_a_path_outside_the_thread_is_refused(self, tmp_path):
        _thread(tmp_path, stubs=False)
        for link in ("../../etc", "/etc", "./sessions/nested", "./"):
            assert "error" in _reply(index_directory(str(tmp_path), "t", link)), link

    def test_filesystem_metadata_is_not_content(self, tmp_path):
        """A real thread carried fifty of these, and one took a session's id.

        `._20260125-x.md` sorts before `20260125-x.md`, so the AppleDouble file
        claimed that session's id and the real file was demoted to `-2`.
        """
        d = _thread(tmp_path, stubs=False)
        (d / "sessions").mkdir(parents=True, exist_ok=True)
        for n in ("20260125-real.md", ".DS_Store", "._20260125-real.md", "._.DS_Store"):
            (d / "sessions" / n).write_text("x\n")
        assert _reply(index_directory(str(tmp_path), "t", "./sessions")) == {}
        entries = idx.read(d, "sessions")
        assert [(e.id, e.link) for e in entries] == [
            ("20260125-real", "./sessions/20260125-real.md")]

    def test_a_decision_with_invalid_yaml_is_told_what_is_wrong(self, tmp_path):
        """Blaming a missing state sends the reader to the wrong fix: the
        state is fine, the file just cannot be parsed."""
        d = _thread(tmp_path, stubs=False)
        (d / "decisions").mkdir(parents=True, exist_ok=True)
        (d / "decisions" / "20260619-lot.md").write_text(
            "---\nstate: locked\nsummary: Lot 4 579 subdivides: 6 736 633.\n---\nx\n")
        r = _reply(index_file(str(tmp_path), "t", "./decisions/20260619-lot.md"))
        assert r["error"] == "FRONTMATTER_UNPARSEABLE"
        # the parser's own complaint, with a position, rather than a guess
        assert "line 3" in r["detail"]

    def test_metadata_is_refused_even_when_named_explicitly(self, tmp_path):
        d = _thread(tmp_path, stubs=False)
        (d / "sessions").mkdir(parents=True, exist_ok=True)
        (d / "sessions" / ".DS_Store").write_text("x\n")
        assert _reply(index_file(str(tmp_path), "t", "./sessions/.DS_Store"))["error"] == "METADATA"

    def test_a_missing_directory_is_an_error_not_silence(self, tmp_path):
        """create lays all three down, so a missing one means something is wrong."""
        d = _thread(tmp_path, stubs=False)
        import shutil
        shutil.rmtree(d / "artifacts", ignore_errors=True)
        r = _reply(index_directory(str(tmp_path), "t", "./artifacts"))
        assert r["error"] == "NO_SUCH_DIRECTORY" and r["detail"] == "artifacts"

    def test_a_bad_kind_is_refused(self, tmp_path):
        _thread(tmp_path, stubs=False)
        assert _reply(index_directory(str(tmp_path), "t", "./todos"))["error"] == "NOT_INDEXABLE"


class TestRoundTrip:
    """Nothing is written that the index cannot read back."""

    def test_a_description_with_a_line_break_is_refused(self, tmp_path):
        """The third field on the line, and the one that is free prose. It
        truncated at the break and orphaned the rest."""
        d = _thread(tmp_path)
        (d / "artifacts" / "20260101-a-note.md").write_text("x")
        out = _reply(index_file(str(tmp_path), "t", "./artifacts/20260101-a-note.md",
                                "one\ntwo"))
        assert out["error"] == "UNREPRESENTABLE" and "description" in out["detail"]
        assert idx.read(d, "artifacts") == []

    def test_a_description_is_stored_without_its_padding(self, tmp_path):
        """Trailing space does not survive a line, and stripping it is right
        where refusing it would only be pedantic."""
        d = _thread(tmp_path)
        (d / "artifacts" / "20260101-a-note.md").write_text("x")
        index_file(str(tmp_path), "t", "./artifacts/20260101-a-note.md", "  one  ")
        assert idx.read(d, "artifacts")[0].description == "one"

    def test_a_decision_title_may_hold_a_bracket(self, tmp_path):
        """Its index line carries the id, not the title, so there is nothing
        for a bracket in the title to break."""
        d = _thread(tmp_path)
        out = _reply(log_decision(str(tmp_path), "t", "Use [brackets] here",
                                  "Chose brackets.", "body"))
        assert "error" not in out
        assert len(idx.read(d, "decisions")) == 1

    def test_a_session_slug_cannot_corrupt_its_line(self, tmp_path):
        """The slug reached the title raw, so one bracket lost the entry."""
        d = _thread(tmp_path)
        save_session(str(tmp_path), "t", "my [topic]", "s", "k", body="# x\n",
                     recently=["x"], up_next=[])
        assert len(idx.read(d, "sessions")) == 1

    def test_the_check_follows_the_line_format(self, tmp_path):
        """Not a second list of characters to keep in step with the pattern:
        the entry is rendered and read back through the pattern itself."""
        entry = idx.Entry("20260101-a", "active", "Fine title", "./todos/a.md", "fine")
        assert idx.unrepresentable(entry) is None
        entry.description = "one -- two"
        assert idx.unrepresentable(entry) is None
        entry.title = "broken ] title"
        assert idx.unrepresentable(entry) == "title cannot be read back from a line"

    def test_a_field_that_comes_back_changed_counts_as_lost(self, tmp_path):
        """The line still matches, so matching is not the test: the fields are
        compared. Trailing space on the last field is eaten by the pattern's
        own `\\s*$`, which is why the tools strip before they build an entry."""
        entry = idx.Entry("20260101-a", "active", "T", "./todos/a.md", "padded  ")
        assert idx.unrepresentable(entry) == "description cannot be read back from a line"


class TestRenderedText:
    """User text also has to survive the render, not only the index line.

    `TestRoundTrip` above checks that an entry parses back out of a line, and
    a line is indifferent to backslashes, so none of it can catch a title the
    renderer chokes on.
    """

    @pytest.mark.parametrize("title", [
        r"Fix the \d{4} regex",
        r"C:\temp\x",
        r"see \g<id>",
        r"Escape the \n here",
    ])
    def test_a_backslash_in_a_todo_title_survives_the_render(self, tmp_path, title):
        """Three of these raised out of `re.sub` after the entry was already
        written, so every later write on the thread raised the same way and no
        tool could reach the thread again. The fourth rendered a real newline
        and split the entry in half, which is the quiet one.
        """
        d = _thread(tmp_path)
        assert "error" not in _reply(add_todo(str(tmp_path), "t", title, "./todos/x.md",
                                          state="next"))
        assert idx.read(d, "todos")[0].title == title
        first = (d / "README.md").read_text().split("## Todos\n\n")[1].split("\n")[0]
        assert title in first

    def test_a_backslash_in_the_status_survives_the_render(self, tmp_path):
        """The Status paragraph is substituted the same way, and a save has
        already written the log and its index entry by the time it runs."""
        d = _thread(tmp_path)
        status = r"Chasing the \d{4} parser bug"
        out = _reply(save_session(str(tmp_path), "t", "s", "A summary.", "k",
                                  body="# x\n", recently=[status], up_next=[]))
        assert "error" not in out
        assert status in (d / "README.md").read_text()


class TestReadmeShape:
    def test_a_v1_readme_is_refused_rather_than_appended_to(self, tmp_path):
        """The Frankenstein case: a real migration hit this and was told it worked.

        A v1 README has `**Next steps**:` as bold text inside `## Quick Resume`,
        not a heading, so the renderer used to staple a second next-step list
        onto an intact v1 document and return success.
        """
        d = _thread(tmp_path)
        (d / "README.md").write_text(
            "# Thread: t\n\n## Quick Resume\n\n**Next steps**:\n- something v1\n\n"
            "## Problem\n\nold format\n"
        )
        out = add_todo(str(tmp_path), "t", "New", "./todos/a.md")
        assert "not a schema 2 README" in out
        text = (d / "README.md").read_text()
        assert "## Todos" not in text
        assert "## Next steps" not in text
        assert "**Indexes**:" not in text
        assert "old format" in text

    def test_a_legacy_readme_stays_writable_and_is_converted(self, tmp_path):
        d = _thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace("## Todos", "## Next steps"))
        out = _reply(add_todo(str(tmp_path), "t", "New", "./todos/a.md"))
        assert "id" in out
        text = p.read_text()
        assert "## Todos" in text and "## Next steps" not in text

    def test_a_readme_with_both_todo_headings_is_refused_and_untouched(self, tmp_path):
        d = _thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace(
            "## About", "## Next steps\n\n- old list\n\n## About"))
        before = p.read_text()
        out = add_todo(str(tmp_path), "t", "New", "./todos/a.md")
        assert "both `## Todos` and `## Next steps`" in out
        assert p.read_text() == before
        assert idx.read(d, "todos") == []

    def test_a_missing_status_is_added_above_the_footer(self, tmp_path):
        d = _thread(tmp_path)
        p = d / "README.md"
        p.write_text("# t\n\n## Todos\n\n- None\n\n---\n\n**Indexes**: x\n")
        save_session(str(tmp_path), "t", "s", "Sum.", "k", "# S\n",
                     recently=["One."], up_next=[])
        text = p.read_text()
        assert text.index("## Status") < text.index("**Indexes**")

    def test_a_status_section_at_the_end_does_not_swallow_the_footer(self, tmp_path):
        d = _thread(tmp_path)
        p = d / "README.md"
        p.write_text("# t\n\n## Todos\n\n- None\n\n## Status\n\nold\n\n---\n\n**Indexes**: x\n")
        save_session(str(tmp_path), "t", "s", "Sum.", "k", "# S\n",
                     recently=["One."], up_next=[])
        text = p.read_text()
        assert "**Indexes**: x" in text and "old" not in text

    def test_a_refusal_writes_nothing_at_all(self, tmp_path):
        """Checked before anything mutates, so retrying is clean.

        Recording the entry and refusing the render left a real migration with
        two identical todos: the assistant fixed the README and repeated the
        call, which is what anyone would do.
        """
        d = _thread(tmp_path)
        (d / "README.md").write_text("# Thread: t\n\n## Quick Resume\n\nv1\n")
        add_todo(str(tmp_path), "t", "New", "./todos/a.md")
        assert idx.read(d, "todos") == []

        (d / "README.md").write_text("# t\n\n## Todos\n\n- None\n\n## About\n\nx\n")
        add_todo(str(tmp_path), "t", "New", "./todos/a.md")
        assert [e.title for e in idx.read(d, "todos")] == ["New"]


class TestInvariant:
    @pytest.mark.parametrize("started,next_,backlog,parked", [
        (1, 2, 0, 0), (0, 7, 3, 0), (0, 0, 2, 3), (2, 6, 4, 1)])
    def test_readme_always_equals_the_projection(self, tmp_path, started, next_,
                                                 backlog, parked):
        """Sliced to the next heading rather than the next blank line, and run
        over every tier, so the counts line is a second paragraph the
        comparison has to cover.
        """
        d = _thread(tmp_path)
        ws = str(tmp_path)
        for state, count in (("started", started), ("next", next_),
                             ("backlog", backlog), ("parked", parked)):
            for i in range(count):
                add_todo(ws, "t", f"{state}{i}", "./s.md", state=state)
        from ai_workspace.threads.v2 import render
        expected = render.todos_body(d)
        after = (d / "README.md").read_text().split("## Todos\n\n")[1]
        section = re.split(r"(?m)^#{2,} ", after)[0]
        assert section.strip() == expected.strip()


class TestSaveSession:
    def test_writes_session_status_and_dates(self, tmp_path):
        d = _thread(tmp_path)
        out = save_session(str(tmp_path), "t", "growcer-prep", "Prepped the round.",
                           "growcer, interview",
                           body="# Session\n\nWhat happened.\n",
                           recently=["Round 3 booked for Friday."],
                           up_next=["Prep the case study."])
        sid = _only_id(d, "sessions")
        assert _reply(out) == {"id": sid}
        text = (d / "sessions" / f"{sid}.md").read_text()
        fields, _ = split_frontmatter(text)
        assert fields["summary"] == "Prepped the round."
        assert "What happened." in text
        readme = (d / "README.md").read_text()
        assert "Round 3 booked for Friday." in readme
        assert "Prep the case study." in readme
        assert "**Last Session**:" in readme

    def test_the_body_replaces_whatever_the_file_held(self, tmp_path):
        """A save is one write rather than an append, so the body is the log."""
        d = _thread(tmp_path)
        from ai_workspace.threads.v2 import session
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n\nWhat happened.\n",
                     ["x"], [])
        p = session.session_path(d, _only_id(d, "sessions"))
        text = p.read_text()
        assert "What happened." in text
        assert split_frontmatter(text)[0]["summary"] == "s"

    def test_a_file_written_before_the_save_is_indexed(self, tmp_path):
        """A session file that exists before the save still gets an index
        entry, so resume lists it."""
        d = _thread(tmp_path)
        from datetime import date

        from ai_workspace.threads.v2 import ids, session
        sid = ids.make_id(date.today(), "topic")
        p = session.session_path(d, sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Session: topic\n\nWritten directly.\n")
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n", ["x"], [])
        assert [e.id for e in idx.read(d, "sessions")] == [sid]

    def test_a_blank_body_is_refused_and_the_file_kept(self, tmp_path):
        """A blank body would replace the file with frontmatter alone, so it is
        refused and the file is left as it was."""
        d = _thread(tmp_path)
        from datetime import date

        from ai_workspace.threads.v2 import ids, session
        p = session.session_path(d, ids.make_id(date.today(), "topic"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# Session: topic\n\nWritten directly.\n")
        for blank in ("", " \n"):
            reply = save_session(str(tmp_path), "t", "topic", "s", "k", blank, ["x"], [])
            assert json.loads(reply) == {"error": "BODY_EMPTY"}
        assert p.read_text() == "# Session: topic\n\nWritten directly.\n"

    def test_saving_twice_indexes_once(self, tmp_path):
        d = _thread(tmp_path)
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n", ["x"], [])
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n", ["x"], [])
        assert len(idx.read(d, "sessions")) == 1

    def test_saving_twice_writes_one_session(self, tmp_path):
        d = _thread(tmp_path)
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n", ["x"], [])
        save_session(str(tmp_path), "t", "topic", "s2", "k", "# Again\n", ["x"], [])
        assert len(idx.read(d, "sessions")) == 1
        assert "Again" in (d / "sessions" / f"{_only_id(d, 'sessions')}.md").read_text()

    def test_last_session_survives_for_archive(self, tmp_path):
        """archive_thread greps this line; a render must never drop it."""
        d = _thread(tmp_path)
        save_session(str(tmp_path), "t", "topic", "s", "k", "# Session\n", ["x"], [])
        import re
        assert re.search(r"(?m)^\*\*Last Session\*\*: \d{4}-\d{2}-\d{2}$",
                         (d / "README.md").read_text())

    def test_refused_on_schema_1(self, tmp_path):
        _thread(tmp_path, "old", schema=1)
        assert "NEEDS_MIGRATION" in save_session(
            str(tmp_path), "old", "s", "s", "k", "# Session\n", ["a"], [])


class TestDating:
    """A file that does not say when it is from is dated by the caller or not at all.

    Nothing is inferred from other files in the thread. A session mentioning a
    filename was read as evidence of when it was made, which it is not, and a
    plausible wrong date is the one kind of error nothing downstream can see.
    """

    def _artifact(self, tmp_path, name):
        d = _thread(tmp_path)
        (d / "artifacts").mkdir(parents=True, exist_ok=True)
        (d / "artifacts" / name).write_text("x\n")
        return d

    def test_an_undated_file_is_marked_unknown(self, tmp_path):
        d = self._artifact(tmp_path, "orphan.md")
        (d / "sessions" / "20260607-real.md").write_text("wrote orphan.md today\n")
        reply = _reply(index_file(str(tmp_path), "t", "./artifacts/orphan.md"))
        assert reply["id"] == "19700101-orphan"
        assert reply["undated"] is True

    def test_a_supplied_date_is_used(self, tmp_path):
        self._artifact(tmp_path, "orphan.md")
        reply = _reply(index_file(
            str(tmp_path), "t", "./artifacts/orphan.md", date="2026-07-27"))
        assert reply["id"] == "20260727-orphan"
        assert "undated" not in reply

    def test_the_filename_wins_over_a_supplied_date(self, tmp_path):
        self._artifact(tmp_path, "20260101-dated.md")
        reply = _reply(index_file(
            str(tmp_path), "t", "./artifacts/20260101-dated.md", date="2026-07-27"))
        assert reply["id"] == "20260101-dated"

    def test_a_date_repairs_an_unknown_entry_and_reports_the_old_id(self, tmp_path):
        d = self._artifact(tmp_path, "orphan.md")
        index_file(str(tmp_path), "t", "./artifacts/orphan.md")
        reply = _reply(index_file(
            str(tmp_path), "t", "./artifacts/orphan.md", date="2026-07-27"))
        assert reply == {"id": "20260727-orphan", "was": "19700101-orphan"}
        assert [e.id for e in idx.read(d, "artifacts")] == ["20260727-orphan"]

    def test_a_repaired_entry_moves_to_where_its_date_puts_it(self, tmp_path):
        d = self._artifact(tmp_path, "orphan.md")
        (d / "artifacts" / "20260301-early.md").write_text("x\n")
        (d / "artifacts" / "20260901-late.md").write_text("x\n")
        index_directory(str(tmp_path), "t", "./artifacts")
        index_file(str(tmp_path), "t", "./artifacts/orphan.md", date="2026-06-01")
        assert [e.id for e in idx.read(d, "artifacts")] == [
            "20260301-early", "20260601-orphan", "20260901-late"]

    def test_a_repair_keeps_the_description(self, tmp_path):
        d = self._artifact(tmp_path, "orphan.md")
        index_file(str(tmp_path), "t", "./artifacts/orphan.md", "what it holds")
        index_file(str(tmp_path), "t", "./artifacts/orphan.md", date="2026-07-27")
        assert idx.read(d, "artifacts")[0].description == "what it holds"

    def test_an_unparseable_date_is_refused_and_writes_nothing(self, tmp_path):
        d = self._artifact(tmp_path, "orphan.md")
        reply = _reply(index_file(
            str(tmp_path), "t", "./artifacts/orphan.md", date="last July"))
        assert reply["error"] == "DATE_INVALID"
        assert not idx.index_path(d, "artifacts").exists()

    def test_redating_to_the_same_date_reports_no_change(self, tmp_path):
        self._artifact(tmp_path, "orphan.md")
        index_file(str(tmp_path), "t", "./artifacts/orphan.md", date="2026-07-27")
        reply = _reply(index_file(
            str(tmp_path), "t", "./artifacts/orphan.md", date="2026-07-27"))
        assert reply == {"id": "20260727-orphan"}


def test_save_session_has_no_status_and_requires_both_lists():
    import inspect
    params = inspect.signature(save_session).parameters
    assert "status" not in params
    for name in ("recently", "up_next"):
        assert params[name].default is inspect.Parameter.empty


class TestStatusLists:
    @staticmethod
    def _save(tmp_path, **kw):
        return _reply(save_session(str(tmp_path), "t", "s", "Sum.", "k", "# Session\n", **kw))

    @staticmethod
    def _status(d):
        return (d / "README.md").read_text().split("## Status\n\n")[1].split("## ")[0]

    def test_status_is_written_in_the_fixed_layout(self, tmp_path):
        d = _thread(tmp_path)
        self._save(tmp_path, recently=["One.", "Two."], up_next=[])
        assert self._status(d) == "**Recently**\n- One.\n- Two.\n\n**Up next**\n- None\n\n"

    def test_an_id_shaped_item_is_written_as_given_and_never_resolved(self, tmp_path):
        d = _thread(tmp_path)
        (d / "todos" / "a.md").write_text("x\n")
        tid = _reply(add_todo(str(tmp_path), "t", "Add CSV export", "./todos/a.md"))["id"]
        retire_todo(str(tmp_path), "t", tid, "done")
        out = self._save(tmp_path, recently=[tid, "20260101-some-decision"], up_next=[tid])
        assert "error" not in out
        status = self._status(d)
        assert f"- {tid}\n" in status and "- 20260101-some-decision\n" in status
        assert "](" not in status

    def test_a_sentence_that_mentions_an_id_is_written_as_given(self, tmp_path):
        d = _thread(tmp_path)
        self._save(tmp_path, recently=["Finished 20260101-nothing today."], up_next=[])
        assert "- Finished 20260101-nothing today." in self._status(d)

    @pytest.mark.parametrize("kw,code", [
        ({"recently": [], "up_next": []}, "RECENTLY_EMPTY"),
        ({"recently": ["a", "b", "c", "d"], "up_next": []}, "TOO_MANY_ITEMS"),
        ({"recently": ["a"], "up_next": ["a", "b", "c", "d"]}, "TOO_MANY_ITEMS"),
        ({"recently": ["a"], "up_next": ["   "]}, "ITEM_EMPTY"),
        ({"recently": ["two\nlines"], "up_next": []}, "ITEM_HAS_LINE_BREAK"),
    ])
    def test_a_refusal_writes_nothing_at_all(self, tmp_path, kw, code):
        d = _thread(tmp_path)
        before = (d / "README.md").read_text()
        sessions_before = sorted(p.name for p in (d / "sessions").iterdir())
        out = self._save(tmp_path, **kw)
        assert out["error"] == code
        assert (d / "README.md").read_text() == before
        assert sorted(p.name for p in (d / "sessions").iterdir()) == sessions_before
        assert idx.read(d, "sessions") == []

    def test_too_many_names_the_list_and_the_limit(self, tmp_path):
        _thread(tmp_path)
        out = self._save(tmp_path, recently=["a"], up_next=["a", "b", "c", "d"])
        assert out == {"error": "TOO_MANY_ITEMS", "detail": "up_next", "limit": 3}

    def test_three_items_each_is_accepted(self, tmp_path):
        _thread(tmp_path)
        out = self._save(tmp_path, recently=["a", "b", "c"], up_next=["d", "e", "f"])
        assert "error" not in out

    def test_a_paragraph_status_is_replaced_by_the_lists(self, tmp_path):
        d = _thread(tmp_path)
        self._save(tmp_path, recently=["New."], up_next=[])
        status = self._status(d)
        assert status.startswith("**Recently**\n- New.")
        assert "\nx\n" not in status

    def test_a_legacy_readme_is_converted_by_a_save(self, tmp_path):
        d = _thread(tmp_path)
        readme = d / "README.md"
        readme.write_text(readme.read_text().replace("## Todos", "## Next steps"))
        self._save(tmp_path, recently=["a"], up_next=[])
        text = readme.read_text()
        assert "## Todos" in text and "## Next steps" not in text


def about_of(d):
    text = (d / "README.md").read_text()
    m = re.search(r"## About\n\n(.*?)(?=\n## |\n---|\Z)", text, re.DOTALL)
    return m.group(1).strip() if m else ""


class TestAbout:
    def test_replaces_about_and_leaves_the_rest(self, tmp_path):
        from ai_workspace.threads.v2 import render
        d = _thread(tmp_path)
        render.render(d)
        out = _reply(set_about(str(tmp_path), "t", "Planning the kitchen renovation."))
        assert out == {"words": 4}
        text = (d / "README.md").read_text()
        assert about_of(d) == "Planning the kitchen renovation."
        assert "## Status\n\nx" in text and text.count("**Indexes**:") == 1
        assert text.index("## About") < text.index("**Indexes**:")

    def test_fifty_words_are_accepted_across_lines(self, tmp_path):
        _thread(tmp_path)
        words = " ".join(["w"] * 25) + "\n\n" + " ".join(["w"] * 25)
        assert "error" not in _reply(set_about(str(tmp_path), "t", words))

    @pytest.mark.parametrize("text,code", [
        ("", "ABOUT_EMPTY"), ("  \n ", "ABOUT_EMPTY"),
        (" ".join(["w"] * 51), "ABOUT_TOO_LONG"),
        ("Intro.\n## Not a heading here", "ABOUT_UNREPRESENTABLE"),
        ("Intro.\n---\nmore", "ABOUT_UNREPRESENTABLE"),
    ])
    def test_a_refusal_writes_nothing(self, tmp_path, text, code):
        d = _thread(tmp_path)
        before = (d / "README.md").read_text()
        assert _reply(set_about(str(tmp_path), "t", text))["error"] == code
        assert (d / "README.md").read_text() == before

    def test_too_long_reports_the_count_and_limit(self, tmp_path):
        _thread(tmp_path)
        out = _reply(set_about(str(tmp_path), "t", " ".join(["w"] * 51)))
        assert out == {"error": "ABOUT_TOO_LONG", "limit": 50, "words": 51}

    def test_unrepresentable_names_the_line(self, tmp_path):
        _thread(tmp_path)
        out = _reply(set_about(str(tmp_path), "t", "Intro.\n## Heading"))
        assert out["detail"] == "## Heading"

    def test_a_backslash_survives(self, tmp_path):
        _thread(tmp_path)
        set_about(str(tmp_path), "t", r"Parsing \d{4} and \1 groups.")
        assert r"Parsing \d{4} and \1 groups." in (tmp_path / "threads/t/README.md").read_text()

    def test_a_missing_about_is_added_above_the_footer(self, tmp_path):
        from ai_workspace.threads.v2 import render
        d = _thread(tmp_path)
        (d / "README.md").write_text(
            "# Thread: t\n\n## Status\n\nx\n\n## Todos\n\n- None\n"
        )
        render.render(d)
        set_about(str(tmp_path), "t", "New.")
        text = (d / "README.md").read_text()
        assert text.index("## About\n\nNew.") < text.index("**Indexes**:")

    def test_a_missing_about_is_appended_without_a_footer(self, tmp_path):
        d = _thread(tmp_path)
        (d / "README.md").write_text("# Thread: t\n\n## Todos\n\n- None\n")
        set_about(str(tmp_path), "t", "New.")
        assert about_of(d) == "New."

    def test_a_legacy_readme_is_converted(self, tmp_path):
        d = _thread(tmp_path)
        (d / "README.md").write_text(
            "# Thread: t\n\n## Status\n\nx\n\n## Next steps\n\n- None\n\n## About\n\ny\n"
        )
        set_about(str(tmp_path), "t", "New.")
        text = (d / "README.md").read_text()
        assert "## Todos" in text and "## Next steps" not in text


class TestStars:
    def _starrable(self, tmp_path, name="20260101-notes.md"):
        d = _thread(tmp_path)
        index_file(str(tmp_path), "t", TestArtifacts()._artifact(d, name))
        return d, str(tmp_path), _only_id(d, "artifacts")

    def test_star_a_current_artifact(self, tmp_path):
        d, ws, aid = self._starrable(tmp_path)
        before = (d / "artifacts-index.md").read_bytes()
        assert _reply(star_artifact(ws, "t", aid, "the user asks about tone")) == {"id": aid}
        assert stars.read(d) == [stars.Star(aid, "the user asks about tone")]
        assert (d / "artifacts-index.md").read_bytes() == before

    def test_restarring_replaces_the_trigger_in_place(self, tmp_path):
        d, ws, a = self._starrable(tmp_path)
        index_file(ws, "t", TestArtifacts()._artifact(d, "20260102-other.md"))
        b = _only_id(d, "artifacts")
        star_artifact(ws, "t", a, "old a")
        star_artifact(ws, "t", b, "old b")
        star_artifact(ws, "t", a, "new")
        assert stars.read(d) == [stars.Star(a, "new"), stars.Star(b, "old b")]

    @pytest.mark.parametrize("when, code", [
        ("", "WHEN_EMPTY"), ("   ", "WHEN_EMPTY"),
        ("line one\nline two", "WHEN_HAS_LINE_BREAK"),
        ("one\x0btwo", "WHEN_HAS_LINE_BREAK"), ("one\u2028two", "WHEN_HAS_LINE_BREAK"),
        ("x" * 201, "WHEN_TOO_LONG")])
    def test_a_bad_trigger_is_refused_and_writes_nothing(self, tmp_path, when, code):
        d, ws, aid = self._starrable(tmp_path)
        reply = _reply(star_artifact(ws, "t", aid, when))
        assert reply["error"] == code
        if code == "WHEN_TOO_LONG":
            assert reply["detail"] == "200"
        assert not (d / "artifacts-starred.md").exists()

    def test_an_unknown_id_is_refused(self, tmp_path):
        d, ws, _aid = self._starrable(tmp_path)
        assert _reply(star_artifact(ws, "t", "20260101-nope", "x")) == \
            {"error": "NO_SUCH_ENTRY", "detail": "20260101-nope"}
        assert not (d / "artifacts-starred.md").exists()

    def test_a_retired_id_is_refused(self, tmp_path):
        _d, ws, aid = self._starrable(tmp_path)
        retire_artifact(ws, "t", aid, "stale")
        assert _reply(star_artifact(ws, "t", aid, "x"))["error"] == "NO_SUCH_ENTRY"

    def test_when_is_required(self):
        assert inspect.signature(star_artifact).parameters["when"].default \
            is inspect.Parameter.empty

    def test_unstar_removes_the_line(self, tmp_path):
        d, ws, aid = self._starrable(tmp_path)
        star_artifact(ws, "t", aid, "x")
        assert _reply(unstar_artifact(ws, "t", aid)) == {"id": aid} and stars.read(d) == []

    def test_unstar_refuses_an_id_with_no_star(self, tmp_path):
        _d, ws, aid = self._starrable(tmp_path)
        assert _reply(unstar_artifact(ws, "t", aid)) == {"error": "NOT_STARRED", "detail": aid}

    def test_reindexing_the_description_keeps_the_star(self, tmp_path):
        d, ws, aid = self._starrable(tmp_path)
        star_artifact(ws, "t", aid, "trigger")
        index_file(ws, "t", "./artifacts/20260101-notes.md", "a new description")
        assert stars.read(d) == [stars.Star(aid, "trigger")]

    def test_retiring_drops_the_star_and_returns_its_trigger(self, tmp_path):
        d, ws, aid = self._starrable(tmp_path)
        star_artifact(ws, "t", aid, "trigger")
        assert _reply(retire_artifact(ws, "t", aid, "stale")) == \
            {"id": aid, "star_dropped": "trigger"}
        assert stars.read(d) == []

    def test_retiring_an_unstarred_artifact_replies_as_before(self, tmp_path):
        _d, ws, aid = self._starrable(tmp_path)
        assert _reply(retire_artifact(ws, "t", aid, "stale")) == {"id": aid}

    def test_a_refused_retire_keeps_the_star(self, tmp_path):
        d, ws, aid = self._starrable(tmp_path)
        star_artifact(ws, "t", aid, "trigger")
        assert _reply(retire_artifact(ws, "t", aid, "bogus"))["error"] == "STATE_UNKNOWN"
        assert stars.read(d) == [stars.Star(aid, "trigger")]

    def test_redating_moves_the_star(self, tmp_path):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        index_file(ws, "t", TestArtifacts()._artifact(d, "orphan.md"))
        aid = _only_id(d, "artifacts")
        assert aid == "19700101-orphan"
        star_artifact(ws, "t", aid, "trigger")
        index_file(ws, "t", "./artifacts/orphan.md", date="2026-07-27")
        assert stars.read(d) == [stars.Star("20260727-orphan", "trigger")]

    def test_unstarring_lists_it_back_under_artifacts(self, tmp_path):
        from ai_workspace.threads.v2.thread import compose
        d, ws, aid = self._starrable(tmp_path)
        star_artifact(ws, "t", aid, "trigger")
        assert "## Artifacts (0)" in compose(d, "t")
        unstar_artifact(ws, "t", aid)
        out = compose(d, "t")
        assert "## Artifacts (1)" in out and "Starred artifacts" not in out

    def test_unstar_clears_an_orphan(self, tmp_path):
        d, ws, _aid = self._starrable(tmp_path)
        stars.write(d, [stars.Star("20260415-notes-old-plan", "x")])
        assert _reply(unstar_artifact(ws, "t", "20260415-notes-old-plan"))["id"] \
            == "20260415-notes-old-plan"
        assert stars.read(d) == []


class TestUnreadableIndex:
    BROKEN = "this line is not an entry"

    @pytest.mark.parametrize("kind,retired", [
        ("todos", False), ("sessions", False), ("decisions", False),
        ("artifacts", False), ("todos", True), ("decisions", True),
        ("artifacts", True),
    ])
    @pytest.mark.parametrize("call", [
        lambda ws, i: add_todo(ws, "t", "New", "./s.md"),
        lambda ws, i: retire_todo(ws, "t", i, "done"),
        lambda ws, i: set_todo_state(ws, "t", i, "parked"),
        lambda ws, i: order_todos(ws, "t", [i]),
        lambda ws, i: log_decision(ws, "t", "D", "s", "b"),
        lambda ws, i: index_file(ws, "t", "./artifacts/x.md"),
        lambda ws, i: index_directory(ws, "t", "./sessions"),
        lambda ws, i: save_session(ws, "t", "s", "s", "k", "# S\n", ["a"], []),
        lambda ws, i: set_about(ws, "t", "x"),
        lambda ws, i: star_artifact(ws, "t", "20260101-x", "when needed"),
    ])
    def test_every_write_tool_refuses_a_damaged_index_and_writes_nothing(
            self, tmp_path, kind, retired, call):
        d = _thread(tmp_path)
        ws = str(tmp_path)
        i = _reply(add_todo(ws, "t", "Old", "./s.md"))["id"]
        (d / "artifacts" / "x.md").write_text("x\n")
        path = idx.index_path(d, kind, retired)
        if kind == "sessions":
            path.write_text("- 20260101-s [S](./sessions/20260101-s.md)\n")
        with path.open("a") as f:
            f.write(f"{self.BROKEN}\n")
        before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
        out = _reply(call(ws, i))
        assert out["error"] == "INDEX_UNREADABLE"
        assert out["detail"] == str(path)
        assert out["lines"][0]["text"] == self.BROKEN
        assert {p: p.read_bytes() for p in d.rglob("*") if p.is_file()} == before

    def test_a_title_that_read_would_split_is_refused_before_it_is_written(self, tmp_path):
        _thread(tmp_path)
        out = _reply(add_todo(str(tmp_path), "t", "Fix\u2028thing", "./s.md"))
        assert "error" in out
        assert "line break" in json.dumps(out)
        assert idx.damage(tmp_path / "threads" / "t") is None

    def test_resume_refuses_a_damaged_index(self, tmp_path):
        from mcp_server import resume_thread
        d = _thread(tmp_path)
        idx.index_path(d, "todos").write_text(f"{self.BROKEN}\n")
        out = resume_thread(str(tmp_path), "t")
        assert "INDEX_UNREADABLE" in out and self.BROKEN in out
