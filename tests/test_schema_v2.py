"""Schema 2 primitives: schema detection, indexes, rendering, sessions, dates."""

import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))
sys.path.insert(0, str(Path(__file__).parent.parent / "skills" / "threads" / "scripts"))

from ai_workspace.threads import marker, schema
from ai_workspace.threads.v2 import ids, render, session, stars
from ai_workspace.threads.v2 import index as idx
from ai_workspace.threads.v2 import thread as v2


@pytest.fixture(autouse=True)
def _isolated_config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_WORKSPACE_CONFIG_DIR", str(tmp_path / "_config"))


def _todos(thread_dir, *pairs):
    """Write the todos index in the order given, which is what order means."""
    idx.write(thread_dir, "todos", [
        idx.Entry(f"20260101-{slug}", state, slug.upper(), f"./todos/{slug}.md")
        for slug, state in pairs
    ])


def _v2_thread(tmp_path, name="t"):
    d = tmp_path / "threads" / name
    for sub in ("sessions", "decisions", "artifacts", "attachments", "todos"):
        (d / sub).mkdir(parents=True)
    (d / "README.md").write_text(
        "# Thread: t\n\n**Started**: 2026-01-01\n**Status**: Active\n"
        "**Last Session**: 2026-01-01\n**Related Threads**: None\n\n"
        "## Status\n\nWhere things stand.\n\n"
        "## Todos\n\n- None\n\n"
        "## About\n\nWhat this is.\n"
    )
    marker.write(d, 2)
    return d


def _sessions(d, *sids, summary=True, body="body\n"):
    """Index one session per id given, each with a summary naming it."""
    for sid in sids:
        front = f'---\ndate: x\nsummary: "Summary of {sid}."\n---\n' if summary else "---\ndate: x\n---\n"
        (d / "sessions" / f"{sid}.md").write_text(front + body)
        idx.add(d, "sessions", idx.Entry(sid, None, sid, f"./sessions/{sid}.md"))


def _big(d, sid="20260109-big"):
    """A newest session over the whole allowance, so every older one is summarized."""
    over = "z" * (int(v2.SESSION_BODY_BUDGET * v2.CHARS_PER_TOKEN) + 1)
    _sessions(d, sid, body=over + "\n")


class TestSessionWindow:
    def test_the_newest_is_full_even_over_budget(self):
        assert v2.session_window([10, 10, 99_999], 100, 5) == (1, 2)

    def test_older_bodies_fill_until_one_does_not_fit(self):
        # 50 fits, 40 fits (10 left), 30 does not; 5 is never pulled forward
        assert v2.session_window([5, 30, 40, 50], 100, 5) == (2, 2)

    def test_summaries_are_capped(self):
        assert v2.session_window([1] * 3 + [200] * 10, 100, 5) == (1, 5)

    def test_no_sessions(self):
        assert v2.session_window([], 100, 5) == (0, 0)


class TestSessionBodies:
    # Ten sessions 20260101-s .. 20260110-s, each body f"BODY-{sid}\n" + "x" * 3990,
    # so three fit in SESSION_BODY_BUDGET * CHARS_PER_TOKEN = 14,000 characters.
    def _ten(self, tmp_path):
        d = _v2_thread(tmp_path)
        for n in range(1, 11):
            sid = f"202601{n:02d}-s"
            _sessions(d, sid, body=f"BODY-{sid}\n" + "x" * 3990)
        return d

    def test_heading_counts_full_summarized_and_total(self, tmp_path):
        out = v2.compose(self._ten(tmp_path), "t")
        assert "## Recent sessions (3 in full, 5 summarized, of 10)" in out
        assert "BODY-20260110-s" in out and "BODY-20260108-s" in out
        assert "BODY-20260107-s" not in out
        assert "Summary of 20260103-s." in out and "Summary of 20260102-s." not in out
        assert "Summary of 20260110-s." not in out   # shown in full, so no summary line

    def test_summaries_then_bodies_newest_last(self, tmp_path):
        out = v2.compose(self._ten(tmp_path), "t")
        assert (out.index("Summary of 20260107-s.") < out.index("BODY-20260108-s")
                < out.index("BODY-20260110-s"))

    def test_a_newest_session_over_the_budget_is_whole(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s", body="y" * 60_000 + "END")
        out = v2.compose(d, "t")
        assert "END" in out and "(1 in full, 0 summarized, of 1)" in out

    def test_a_smaller_older_session_is_not_pulled_forward(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-a", body="TINY")
        _sessions(d, "20260102-b", "20260103-c", body="x" * 10_000)
        out = v2.compose(d, "t")
        assert "TINY" not in out and "Summary of 20260101-a." in out

    def test_a_link_leaving_the_thread_is_never_embedded(self, tmp_path):
        d = _v2_thread(tmp_path)
        (tmp_path / "secret.txt").write_text("OUTSIDE-SECRET\nsummary: leaked\n")
        idx.add(d, "sessions", idx.Entry(
            "20260101-s", None, "20260101-s", "./sessions/../../../secret.txt"))
        assert "OUTSIDE-SECRET" not in v2.compose(d, "t")

    def test_a_symlink_leading_out_is_never_embedded(self, tmp_path):
        d = _v2_thread(tmp_path)
        (tmp_path / "secret.txt").write_text("OUTSIDE-SECRET")
        (d / "sessions").mkdir(exist_ok=True)
        (d / "sessions" / "20260101-s.md").symlink_to(tmp_path / "secret.txt")
        idx.add(d, "sessions", idx.Entry(
            "20260101-s", None, "20260101-s", "./sessions/20260101-s.md"))
        assert "OUTSIDE-SECRET" not in v2.compose(d, "t")

    def test_older_sessions_past_the_window_are_not_opened_for_their_body(
            self, tmp_path, monkeypatch):
        d = self._ten(tmp_path)
        opened = []
        real = v2._session_body
        monkeypatch.setattr(
            v2, "_session_body", lambda td, e: opened.append(e.id) or real(td, e))
        v2.compose(d, "t")
        assert opened == ["20260110-s", "20260109-s", "20260108-s", "20260107-s"]

    def test_the_body_excludes_frontmatter(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s")
        out = v2.compose(d, "t")
        assert "body" in out and "summary:" not in out and "date: x" not in out

    def test_unparseable_frontmatter_still_shows_the_body(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s")
        (d / "sessions" / "20260101-s.md").write_text("---\nsummary: a: b: c\n---\nthe body\n")
        assert "the body" in v2.compose(d, "t")

    def test_a_body_heading_named_like_a_payload_section_is_demoted(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s", body="# Big\n\n## Todos\n\n```\n# not a heading\n```\n")
        out = v2.compose(d, "t")
        assert "### Big" in out and "#### Todos" in out
        assert "\n# not a heading\n" in out          # fenced code is left alone
        assert not re.search(r"(?m)^##? (Big|Todos)$", out)

    def test_a_missing_session_file_does_not_break_resume(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "sessions", idx.Entry("20260101-gone", None, "gone", "./sessions/20260101-gone.md"))
        assert "- 20260101-gone [gone](./sessions/20260101-gone.md)" in v2.compose(d, "t")

    def test_the_size_notice_threshold(self):
        assert v2.SIZE_NOTICE == 54_000

    def test_demote_caps_at_six_hashes(self):
        assert v2._demote("##### a\n###### b\n#nospace\n") == "###### a\n###### b\n#nospace\n"

    def test_demote_skips_tilde_fences(self):
        assert v2._demote("~~~\n# x\n~~~\n# y\n") == "~~~\n# x\n~~~\n### y\n"

    def test_a_file_with_an_unclosed_frontmatter_block_is_still_a_body(self, tmp_path):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s")
        (d / "sessions" / "20260101-s.md").write_text("---\nonly opened\nthe body\n")
        assert "the body" in v2.compose(d, "t")


class TestSessionSummaries:
    """Summary lines, for sessions older than the full ones."""

    def _old(self, tmp_path, **kw):
        d = _v2_thread(tmp_path)
        _sessions(d, "20260101-s", **kw)
        _big(d)
        return d

    def test_each_session_carries_its_summary(self, tmp_path):
        out = v2.compose(self._old(tmp_path), "t")
        assert "- 20260101-s [20260101-s](./sessions/20260101-s.md)\n  Summary of 20260101-s." in out

    def test_a_session_without_a_summary_is_its_line_alone(self, tmp_path):
        out = v2.compose(self._old(tmp_path, summary=False), "t")
        assert "- 20260101-s [20260101-s](./sessions/20260101-s.md)" in out
        assert "  Summary of 20260101-s" not in out

    def test_a_long_frontmatter_block_still_yields_its_summary(self, tmp_path):
        """A fixed-size read cut the closing fence off and returned no summary."""
        d = self._old(tmp_path)
        padding = "".join(f"k{n}: {'x' * 40}\n" for n in range(150))
        (d / "sessions" / "20260101-s.md").write_text(
            f"---\n{padding}summary: Found at the end.\n---\nbody\n")
        assert "  Found at the end." in v2.compose(d, "t")

    def test_unparseable_frontmatter_is_its_line_alone(self, tmp_path):
        d = self._old(tmp_path)
        (d / "sessions" / "20260101-s.md").write_text("---\nsummary: a: b: c\n---\n")
        out = v2.compose(d, "t")
        assert "20260101-s" in out and "not valid YAML" not in out


class TestSchemaDetection:
    def test_absent_marker_is_schema_1(self, tmp_path):
        d = tmp_path / "t"
        d.mkdir()
        assert marker.read(d) == 1

    def test_marker_is_read_not_inferred(self, tmp_path):
        d = tmp_path / "t"
        d.mkdir()
        (d / "schema-version").write_text("7\n")
        assert marker.read(d) == 7

    def test_registered_schema_resolves_to_its_module(self, tmp_path):
        d = _v2_thread(tmp_path)
        thread = schema.at(tmp_path, "t", d)
        assert not isinstance(thread, str)
        assert thread.schema == 2
        assert schema.implementation(thread) is schema.SCHEMAS[2]

    def test_future_schema_is_refused_not_downgraded(self, tmp_path):
        d = tmp_path / "t"
        d.mkdir()
        (d / "schema-version").write_text("99\n")
        err = schema.at(tmp_path, "t", d)
        assert isinstance(err, str)
        assert "SCHEMA_TOO_NEW" in err and "99" in err

    def test_refusal_names_schemas_never_a_plugin_version(self, tmp_path):
        d = tmp_path / "t"
        d.mkdir()
        (d / "schema-version").write_text("99\n")
        err = schema.at(tmp_path, "t", d)
        assert isinstance(err, str)
        assert "3.0" not in err and "plugin version" not in err.lower()

    def test_garbage_marker_is_an_error_not_a_guess(self, tmp_path):
        d = tmp_path / "t"
        d.mkdir()
        (d / "schema-version").write_text("banana\n")
        err = schema.at(tmp_path, "t", d)
        assert isinstance(err, str) and "UNREADABLE_SCHEMA" in err

    def test_readable_range_covers_every_registered_schema(self):
        """The refusal quotes what is registered, not the create-time counter.

        Those diverge on this branch: schema 2 is readable while create still
        writes schema 1, so a message built from CURRENT_SCHEMA would understate
        what the plugin accepts.
        """
        err = json.loads(schema.unsupported_message("t", 99))
        assert err["reads"] == [min(schema.SCHEMAS), max(schema.SCHEMAS)]
        assert err["error"] == "SCHEMA_TOO_NEW"


    def test_last_section_does_not_swallow_the_footer(self, tmp_path):
        d = _v2_thread(tmp_path)
        render.render(d)
        out = v2.compose(d, "t")
        about = out.split("## About\n\n")[1].split("\n##")[0]
        assert "**Indexes**" not in about
        assert about.strip() == "What this is."


class TestIndex:
    @pytest.mark.parametrize("sep", ["\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"])
    def test_a_break_that_read_would_split_on_is_unrepresentable(self, sep):
        entry = idx.Entry("20260101-a", "next", f"x{sep}y", "./a.md")
        assert idx.unrepresentable(entry) == "title contains a line break"

    def test_a_line_that_is_not_an_entry_is_refused_with_its_number(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = idx.index_path(d, "decisions")
        p.write_text("- 20260101-a:locked [A](./decisions/a.md)\n\nnot an entry\n"
                     "- 20260102-b:locked [B](./decisions/b.md)\n")
        with pytest.raises(idx.Unreadable) as e:
            idx.read(d, "decisions")
        assert e.value.lines == [(3, "not an entry")]
        assert e.value.refusal() == {"error": "INDEX_UNREADABLE", "detail": str(p),
                                     "lines": [{"line": 3, "text": "not an entry"}]}

    def test_an_active_todo_reads_as_backlog_and_is_written_back_so(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = idx.index_path(d, "todos")
        p.write_text("- 20260101-a:active [A](./todos/a.md)\n")
        assert [e.state for e in idx.read(d, "todos")] == ["backlog"]
        idx.write(d, "todos", idx.read(d, "todos"))
        assert ":backlog [A]" in p.read_text() and ":active" not in p.read_text()

    def test_an_ungrouped_file_reads_grouped_and_loses_nothing(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = idx.index_path(d, "todos")
        order = [("b1", "backlog"), ("s1", "started"), ("p1", "parked"),
                 ("n1", "next"), ("s2", "started"), ("b2", "backlog")]
        p.write_text("".join(f"- 20260101-{i}:{s} [{i}](./todos/{i}.md)\n"
                             for i, s in order))
        want = [f"20260101-{i}" for i in ("s1", "s2", "n1", "b1", "b2", "p1")]
        assert [e.id for e in idx.read(d, "todos")] == want
        idx.write(d, "todos", idx.read(d, "todos"))
        lines = p.read_text().splitlines()
        assert len(lines) == 6
        assert [ln.split()[1].split(":")[0] for ln in lines] == want

    def test_an_unknown_todo_state_is_an_unreadable_line(self, tmp_path):
        d = _v2_thread(tmp_path)
        line = "- 20260101-a:someday [A](./todos/a.md)"
        idx.index_path(d, "todos").write_text(line + "\n")
        with pytest.raises(idx.Unreadable) as e:
            idx.read(d, "todos")
        assert e.value.lines == [(1, line)]

    def test_a_todo_line_with_no_state_is_unreadable(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.index_path(d, "todos").write_text("- 20260101-a [A](./todos/a.md)\n")
        with pytest.raises(idx.Unreadable):
            idx.read(d, "todos")

    def test_other_kinds_keep_their_state_handling(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.index_path(d, "decisions").write_text(
            "- 20260101-a:weird [A](./decisions/a.md)\n")
        assert idx.read(d, "decisions")[0].state == "weird"
        idx.index_path(d, "todos", retired=True).write_text(
            "- 20260101-a:done [A](./todos/a.md)\n")
        assert idx.read(d, "todos", retired=True)[0].state == "done"

    def test_a_retired_index_is_held_to_the_same_rule(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.index_path(d, "todos", retired=True).write_text(
            "- 20260101-a:done [A](./todos/a.md)\n# heading\n")
        with pytest.raises(idx.Unreadable) as e:
            idx.read(d, "todos", retired=True)
        assert e.value.lines == [(2, "# heading")]

    def test_crlf_and_whitespace_only_lines_are_not_unreadable(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.index_path(d, "decisions").write_bytes(
            b"- 20260101-a:locked [A](./decisions/a.md)  \r\n   \r\n")
        assert [e.id for e in idx.read(d, "decisions")] == ["20260101-a"]

    def test_the_legacy_window_block_is_not_reported(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.index_path(d, "todos").write_text(
            "---\nwindows:\n  next_steps: [20260101-a]\n---\n"
            "- 20260101-a:active [A](./todos/a.md)\n")
        assert len(idx.read(d, "todos")) == 1

    def test_damage_names_the_first_broken_index(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert idx.damage(d) is None
        idx.index_path(d, "sessions").write_text("oops\n")
        broken = idx.damage(d)
        assert broken is not None
        assert broken["detail"] == str(idx.index_path(d, "sessions"))

    def test_missing_index_is_empty_not_an_error(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert idx.read(d, "decisions") == []

    def test_index_is_created_on_first_write(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert not idx.index_path(d, "todos").exists()
        idx.add(d, "todos", idx.Entry("20260101-a", "active", "A", "./todos/a.md"))
        assert idx.index_path(d, "todos").exists()

    def test_a_description_round_trips(self, tmp_path):
        """Only artifacts carry one, and the line is its only home."""
        d = _v2_thread(tmp_path)
        idx.add(d, "artifacts", idx.Entry(
            "20260316-notes", "current", "20260316-notes",
            "./artifacts/20260316-notes.md", "What the auth flow does"))
        line = idx.index_path(d, "artifacts").read_text().strip()
        assert line.endswith(" -- What the auth flow does")
        assert idx.read(d, "artifacts")[0].description == "What the auth flow does"

    def test_a_line_without_one_reads_as_no_description(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "decisions", idx.Entry("20260101-a", "locked", "A", "./decisions/a.md"))
        assert idx.read(d, "decisions")[0].description == ""

    def test_round_trip(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "decisions", idx.Entry("20260101-a", "locked", "A", "./decisions/a.md"))
        idx.add(d, "decisions", idx.Entry("20260102-b", "proposed", "B", "./decisions/b.md"))
        entries = idx.read(d, "decisions")
        assert [(e.id, e.state, e.title) for e in entries] == [
            ("20260101-a", "locked", "A"), ("20260102-b", "proposed", "B")]

    def test_id_grep_is_exact_because_colon_terminates_it(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "decisions", idx.Entry("20260101-prep", "locked", "P", "./decisions/p.md"))
        idx.add(d, "decisions", idx.Entry("20260101-prep-ladder", "locked", "PL", "./decisions/pl.md"))
        text = idx.index_path(d, "decisions").read_text()
        assert text.count("- 20260101-prep:") == 1

    def test_sessions_have_no_state(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "sessions", idx.Entry("20260101-s", None, "S", "./sessions/s.md"))
        assert ":" not in idx.index_path(d, "sessions").read_text().split("[")[0]
        entries = idx.read(d, "sessions")
        assert entries[0].state is None

    def test_a_newer_entry_goes_on_the_end(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "decisions", idx.Entry("20260101-a", "locked", "A", "./decisions/a.md"))
        first = idx.index_path(d, "decisions").read_text()
        idx.add(d, "decisions", idx.Entry("20260102-b", "locked", "B", "./decisions/b.md"))
        assert idx.index_path(d, "decisions").read_text().startswith(first)

    def test_a_retired_todo_goes_where_its_date_puts_it(self, tmp_path):
        """The live list is written whole, by the tool that knows the order.
        `add` only ever appends to the retired index, which is a chronology."""
        d = _v2_thread(tmp_path)
        for slug in ("20260301-z", "20260101-a"):
            idx.add(d, "todos", idx.Entry(slug, "done", slug, f"./todos/{slug}.md"),
                    retired=True)
        assert [e.id for e in idx.read(d, "todos", retired=True)] == [
            "20260101-a", "20260301-z"]

    def test_an_older_entry_goes_where_its_date_puts_it(self, tmp_path):
        """A session recovered from a transcript after later ones were saved."""
        d = _v2_thread(tmp_path)
        for day in ("03", "05"):
            idx.add(d, "sessions", idx.Entry(f"202601{day}-s", None, day, f"./sessions/{day}.md"))
        idx.add(d, "sessions", idx.Entry("20260104-late", None, "late", "./sessions/late.md"))
        entries = idx.read(d, "sessions")
        assert [e.id for e in entries] == [
            "20260103-s", "20260104-late", "20260105-s"]

    def test_a_legacy_window_becomes_the_order_it_stood_for(self, tmp_path):
        """Indexes written before the list carried its own order open with a
        `windows:` block naming the todos Next steps showed. That is a priority
        the user set, so it survives as line order rather than being dropped."""
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"), ("b", "active"), ("c", "active"))
        path = idx.index_path(d, "todos")
        path.write_text(
            "---\nwindows:\n  next_steps: [20260101-c, 20260101-a]\n---\n"
            + path.read_text())
        assert [e.id for e in idx.read(d, "todos")] == [
            "20260101-c", "20260101-a", "20260101-b"]

    def test_a_legacy_window_naming_one_id_twice_yields_one_entry(self, tmp_path):
        """`set_window` checked that every id was known and never that they
        were distinct, so a stored block can name one twice. Read as written
        that put the same entry in the list twice, and because an index is
        rendered whole rather than edited, the next write made the duplicate
        permanent and retiring one left the other."""
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"), ("b", "active"))
        path = idx.index_path(d, "todos")
        path.write_text(
            "---\nwindows:\n  next_steps: [20260101-b, 20260101-b, 20260101-a]\n---\n"
            + path.read_text())
        assert [e.id for e in idx.read(d, "todos")] == ["20260101-b", "20260101-a"]

    def test_a_legacy_window_survives_a_tab_no_parser_accepts(self, tmp_path):
        """One real thread's block is indented with a tab, which is why this is
        read with a pattern rather than a YAML parser."""
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"), ("b", "active"))
        path = idx.index_path(d, "todos")
        path.write_text("---\nwindows:\n\tnext_steps: [20260101-b]\n---\n"
                        + path.read_text())
        assert [e.id for e in idx.read(d, "todos")] == ["20260101-b", "20260101-a"]

    def test_the_next_write_leaves_the_block_behind(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"))
        path = idx.index_path(d, "todos")
        path.write_text("---\nwindows:\n  next_steps: [20260101-a]\n---\n"
                        + path.read_text())
        idx.write(d, "todos", idx.read(d, "todos"))
        assert "windows" not in path.read_text()

    def test_only_a_live_todo_index_is_reordered_by_a_block(self, tmp_path):
        """Nothing ever wrote one anywhere else, and a retired index is a
        chronology, so reordering it would be wrong wherever it came from.
        The block is not tolerated there, so it is refused rather than read."""
        d = _v2_thread(tmp_path)
        idx.write(d, "todos", [
            idx.Entry("20260101-a", "done", "A", "./todos/a.md"),
            idx.Entry("20260102-b", "done", "B", "./todos/b.md"),
        ], retired=True)
        path = idx.index_path(d, "todos", retired=True)
        path.write_text("---\nwindows:\n  next_steps: [20260102-b]\n---\n"
                        + path.read_text())
        with pytest.raises(idx.Unreadable) as e:
            idx.read(d, "todos", retired=True)
        assert e.value.lines[0] == (1, "---")

    def test_only_an_ordered_kind_is_reordered_by_a_block(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.write(d, "decisions", [
            idx.Entry("20260101-a", "locked", "A", "./decisions/a.md"),
            idx.Entry("20260102-b", "locked", "B", "./decisions/b.md"),
        ])
        path = idx.index_path(d, "decisions")
        path.write_text("---\nwindows:\n  next_steps: [20260102-b]\n---\n"
                        + path.read_text())
        with pytest.raises(idx.Unreadable) as e:
            idx.read(d, "decisions")
        assert e.value.lines[0] == (1, "---")

    def test_a_window_naming_a_todo_that_is_gone_is_skipped(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"))
        path = idx.index_path(d, "todos")
        path.write_text(
            "---\nwindows:\n  next_steps: [20260101-retired, 20260101-a]\n---\n"
            + path.read_text())
        assert [e.id for e in idx.read(d, "todos")] == ["20260101-a"]

    def test_retire_moves_the_line_and_sets_state(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "todos", idx.Entry("20260101-a", "active", "A", "./todos/a.md"))
        assert idx.retire(d, "todos", "20260101-a", "done") is None
        live = idx.read(d, "todos")
        gone = idx.read(d, "todos", retired=True)
        assert live == []
        assert (gone[0].id, gone[0].state) == ("20260101-a", "done")

    def test_retire_rejects_a_state_from_another_type(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "todos", idx.Entry("20260101-a", "active", "A", "./todos/a.md"))
        err = idx.retire(d, "todos", "20260101-a", "superseded")
        assert err == {"error": "STATE_UNKNOWN", "detail": "superseded",
                       "allowed": ["done", "dropped"]}

    def test_sessions_do_not_retire(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "sessions", idx.Entry("20260101-s", None, "S", "./sessions/s.md"))
        err = idx.retire(d, "sessions", "20260101-s", "done")
        assert err == {"error": "NOT_RETIRABLE", "detail": "sessions"}


class TestRender:
    def test_a_legacy_heading_is_rendered_as_todos(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace("## Todos", "## Next steps"))
        assert render.blocked(d) is None
        idx.add(d, "todos", idx.Entry("20260101-a", "next", "A", "./todos/a.md"))
        render.render(d)
        text = p.read_text()
        assert "## Todos\n\n- 20260101-a" in text
        assert "## Next steps" not in text
        assert text.count("20260101-a") == 1

    def test_the_refusal_names_the_todos_heading(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "README.md").write_text("# t\n\n## About\n\nx\n")
        assert "`## Todos`" in (render.blocked(d) or "")

    def test_only_todos_is_replaced(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "todos", idx.Entry("20260101-a", "next", "Do a thing", "./todos/a.md"))
        render.render(d)
        text = (d / "README.md").read_text()
        assert "Do a thing" in text
        assert "**Started**: 2026-01-01" in text
        assert "**Related Threads**: None" in text
        assert "Where things stand." in text
        assert "What this is." in text

    def test_hand_edits_outside_todos_survive(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace("Where things stand.", "HAND EDITED"))
        idx.add(d, "todos", idx.Entry("20260101-a", "active", "A", "./todos/a.md"))
        render.render(d)
        assert "HAND EDITED" in p.read_text()

    def test_render_is_idempotent(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "todos", idx.Entry("20260101-a", "active", "A", "./todos/a.md"))
        render.render(d)
        once = (d / "README.md").read_text()
        render.render(d)
        assert (d / "README.md").read_text() == once

    def test_todos_lists_the_next_todos(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "next"), ("b", "next"))
        render.render(d)
        text = (d / "README.md").read_text()
        assert "20260101-a" in text and "20260101-b" in text

    def test_todos_shows_every_started_and_next_todo(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, *[(f"s{n}", "started") for n in range(3)],
               *[(f"n{n}", "next") for n in range(7)],
               *[(f"b{n}", "backlog") for n in range(2)], ("p0", "parked"))
        render.render(d)
        body = (d / "README.md").read_text()
        for n in range(3):
            assert f"20260101-s{n}" in body
        for n in range(7):
            assert f"20260101-n{n}" in body
        assert "20260101-b" not in body and "20260101-p0" not in body

    def test_the_readme_counts_backlog_and_parked(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("s", "started"), ("n", "next"),
               ("b0", "backlog"), ("b1", "backlog"), ("p", "parked"))
        render.render(d)
        assert "2 backlog, 1 parked in [todos](./todos-index.md)." in (
            d / "README.md").read_text()

    def test_only_backlog_reads_as_none_with_its_count(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("b0", "backlog"), ("b1", "backlog"))
        render.render(d)
        assert ("## Todos\n\n- None\n\n"
                "2 backlog, 0 parked in [todos](./todos-index.md).") in (
            d / "README.md").read_text()

    def test_no_counts_line_when_nothing_is_hidden(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("s", "started"), ("n", "next"))
        render.render(d)
        assert "backlog" not in (d / "README.md").read_text().split("## About")[0]

    def test_a_parked_todo_is_not_a_next_step(self, tmp_path):
        d = _v2_thread(tmp_path)
        idx.add(d, "todos", idx.Entry("20260101-a", "next", "A", "./todos/a.md"))
        idx.add(d, "todos", idx.Entry("20260101-b", "parked", "B", "./todos/b.md"))
        render.render(d)
        text = (d / "README.md").read_text()
        assert "20260101-a" in text
        assert "20260101-b" not in text

    def test_line_order_is_what_is_shown_not_date_order(self, tmp_path):
        """A todo added today can belong above one from last year."""
        d = _v2_thread(tmp_path)
        idx.write(d, "todos", [
            idx.Entry("20260301-later", "next", "L", "./todos/l.md"),
            idx.Entry("20260101-older", "next", "O", "./todos/o.md"),
        ])
        render.render(d)
        body = (d / "README.md").read_text()
        assert body.index("20260301-later") < body.index("20260101-older")

    def test_no_active_todos_renders_a_placeholder(self, tmp_path):
        d = _v2_thread(tmp_path)
        render.render(d)
        assert "## Todos\n\n- None" in (d / "README.md").read_text()

    def test_index_links_are_added_once(self, tmp_path):
        d = _v2_thread(tmp_path)
        render.render(d)
        render.render(d)
        assert (d / "README.md").read_text().count("**Indexes**:") == 1


class TestSessionFile:
    def test_a_session_is_named_before_it_is_written(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert session.next_id(d, "my-topic", date(2026, 5, 4)) == "20260504-my-topic"
        assert not (d / "sessions" / "20260504-my-topic.md").exists()
        assert idx.read(d, "sessions") == []

    def test_the_file_exists_before_the_index_points_at_it(self, tmp_path):
        """An index entry for a file that was never written is what the audit
        reports as dangling."""
        d = _v2_thread(tmp_path)
        session.save(d, "topic", "s", "k", "# body\n", today=date(2026, 5, 4))
        entry = idx.read(d, "sessions")[0]
        assert (d / entry.link.lstrip("./")).is_file()

    def test_a_failed_write_leaves_no_entry_pointing_at_nothing(self, tmp_path,
                                                                monkeypatch):
        """Which is the whole reason the file is written first. Only a failing
        write shows the ordering; the end state is the same either way."""
        d = _v2_thread(tmp_path)
        real = Path.write_text

        def refuse(self, *args, **kwargs):
            if self.parent.name == "sessions":
                raise OSError("no space left on device")
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, "write_text", refuse)
        with pytest.raises(OSError):
            session.save(d, "topic", "s", "k", "# body\n", today=date(2026, 5, 4))
        assert idx.read(d, "sessions") == []

    def test_the_same_day_and_slug_is_the_same_session(self, tmp_path):
        d = _v2_thread(tmp_path)
        for _ in range(2):
            session.save(d, "topic", "s", "k", "# body\n", today=date(2026, 5, 4))
        assert len(idx.read(d, "sessions")) == 1

    def test_the_index_title_is_the_slug_as_the_id_spells_it(self, tmp_path):
        """Passed through raw, a slug carrying `]` wrote a line the index could
        not read back, losing the entry."""
        d = _v2_thread(tmp_path)
        sid, _ = session.save(d, "my [topic]", "s", "k", "# b\n", today=date(2026, 5, 4))
        assert [(e.id, e.title) for e in idx.read(d, "sessions")] == [(sid, "my-topic")]

    def test_a_slug_past_the_id_cap_takes_the_capped_spelling(self, tmp_path):
        """`slugify` caps the id, so title and id still agree, which is the
        point, but the title is then the shortened form."""
        d = _v2_thread(tmp_path)
        long = "a-very-long-session-slug-that-runs-past-the-identifier-length-cap"
        sid, _ = session.save(d, long, "s", "k", "# b\n", today=date(2026, 5, 4))
        title = idx.read(d, "sessions")[0].title
        assert title == sid[len("20260504-"):]
        assert len(title) <= ids.MAX_SLUG


class TestIds:
    def test_id_shape(self):
        assert ids.make_id(date(2026, 7, 23), "Prep Ladder!") == "20260723-prep-ladder"

    def test_a_long_title_is_capped_at_a_word_boundary(self):
        """A todo titled from a sentence produced a 90-character id."""
        long = "Restart Claude Code so the .claude/settings.json permission allowlist takes effect"
        got = ids.make_id(date(2026, 9, 8), long)
        assert len(got) <= 9 + ids.MAX_SLUG
        assert got == "20260908-restart-claude-code-so-the-claude-settings-json"
        assert not got.endswith("-")

    def test_a_single_long_word_is_cut_rather_than_kept(self):
        got = ids.make_id(date(2026, 9, 8), "a" * 90)
        assert len(got) == 9 + ids.MAX_SLUG

    def test_a_title_with_nothing_sluggable_still_gets_an_id(self):
        assert ids.make_id(date(2026, 9, 8), "...") == "20260908-untitled"

    def test_accented_latin_keeps_its_letters(self):
        """Dropping the accented character whole made `café` into `caf`."""
        assert ids.slugify("café-notes") == "cafe-notes"
        assert ids.slugify("Réunion") == "reunion"
        assert ids.slugify("naïve façade") == "naive-facade"

    def test_a_name_with_no_latin_still_gets_a_usable_id(self):
        """Nothing transliterates, so the id is a placeholder and the link is
        what identifies the file. Two of them stay distinct."""
        taken = set()
        for _ in range(2):
            got = ids.unique_id(ids.make_id(date(2026, 1, 1), "日本語メモ"), taken)
            taken.add(got)
        assert taken == {"20260101-untitled", "20260101-untitled-2"}

    def test_collisions_get_a_suffix(self):
        assert ids.unique_id("20260101-a", {"20260101-a"}) == "20260101-a-2"
        assert ids.unique_id("20260101-a", {"20260101-a", "20260101-a-2"}) == "20260101-a-3"

    def test_ids_sort_chronologically(self):
        assert sorted(["20260301-b", "20260101-a"])[0] == "20260101-a"


class TestCompose:
    def test_payload_has_every_section(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "decisions" / "20260101-x.md").write_text(
            "---\ntitle: X\nstate: locked\nsummary: Chose X because it is simplest.\n---\n")
        idx.add(d, "decisions", idx.Entry("20260101-x", "locked", "X", "./decisions/20260101-x.md"))
        idx.add(d, "todos", idx.Entry("20260101-a", "next", "A", "./todos/a.md"))
        out = v2.compose(d, "t")
        for section in ("## Status", "## About", "## Todos",
                        "## Decisions in force", "## Artifacts", "## Recent sessions"):
            assert section in out

    def test_the_heading_counts_every_tier(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("s", "started"), ("n0", "next"), ("n1", "next"),
               ("b0", "backlog"), ("b1", "backlog"), ("b2", "backlog"), ("p", "parked"))
        out = v2.compose(d, "t")
        assert "## Todos (1 started, 2 next, 3 backlog, 1 parked)" in out
        assert "## Parked" not in out

    def test_resume_flags_an_empty_next_with_a_backlog(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, *((f"b{n}", "backlog") for n in range(3)))
        assert "Next is empty while the backlog holds 3." in v2.compose(d, "t")
        _todos(d)
        assert "Next is empty" not in v2.compose(d, "t")

    def test_resume_flags_a_crowded_next(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, *((f"n{n}", "next") for n in range(6)))
        assert "Next holds 6, more than five." in v2.compose(d, "t")
        _todos(d, *((f"n{n}", "next") for n in range(5)))
        assert "Next holds" not in v2.compose(d, "t")

    def test_an_active_todo_shows_as_backlog_on_resume(self, tmp_path):
        d = _v2_thread(tmp_path)
        _todos(d, ("a", "active"))
        out = v2.compose(d, "t")
        assert "## Todos (0 started, 0 next, 1 backlog, 0 parked)" in out
        assert "Next is empty while the backlog holds 1." in out

    def test_a_few_attachments_are_listed(self, tmp_path):
        """Cheap enough to be worth saving the caller a directory listing."""
        d = _v2_thread(tmp_path)
        for n in ("survey.pdf", "plan.png"):
            (d / "attachments" / n).write_bytes(b"x")
        (d / "attachments" / ".DS_Store").write_bytes(b"x")
        out = v2.compose(d, "t")
        assert "## Attachments (2)" in out
        assert "plan.png, survey.pdf" in out
        assert "DS_Store" not in out

    def test_many_attachments_are_counted_instead(self, tmp_path):
        """Eighty-six filenames was 15% of a real resume, and nobody read them."""
        d = _v2_thread(tmp_path)
        for i in range(30):
            (d / "attachments" / f"survey-scan-{i}.pdf").write_bytes(b"x")
        out = v2.compose(d, "t")
        assert "## Attachments (30)" in out
        assert "survey-scan-0.pdf" not in out
        assert "List `attachments/`" in out

    def test_decision_summaries_come_from_the_files(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "decisions" / "20260101-x.md").write_text(
            "---\ntitle: X\nstate: locked\nsummary: Chose X because it is simplest.\n---\n")
        idx.add(d, "decisions", idx.Entry("20260101-x", "locked", "X", "./decisions/20260101-x.md"))
        assert "Chose X because it is simplest." in v2.compose(d, "t")

    def test_one_unparseable_decision_does_not_break_the_thread(self, tmp_path):
        """A real thread had twenty-nine of these and would not have opened.

        An unquoted `summary:` containing ": " is invalid YAML, and schema 1
        never parsed it so nobody knew. Resume flags it rather than failing.
        """
        d = _v2_thread(tmp_path)
        (d / "decisions" / "20260619-lot.md").write_text(
            "---\ntitle: Lot\nstate: locked\n"
            "summary: Lot 4 579 257 subdivides per NF plan: 6 736 633 and 6 736 634.\n"
            "---\nbody\n")
        idx.add(d, "decisions", idx.Entry(
            "20260619-lot", "locked", "20260619-lot", "./decisions/20260619-lot.md"))
        out = v2.compose(d, "t")
        assert "20260619-lot" in out
        assert "not valid YAML" in out

    def test_about_then_status_then_todos(self, tmp_path):
        d = _v2_thread(tmp_path)
        out = v2.compose(d, "t")
        assert out.index("## About") < out.index("## Status") < out.index("## Todos (")

    def test_about_and_status_pass_through_verbatim(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace("Where things stand.", "A paragraph, *as written*.\n\nTwo of them."))
        assert "## Status\n\nA paragraph, *as written*.\n\nTwo of them." in v2.compose(d, "t")

    def test_an_empty_about_says_so(self, tmp_path):
        d = _v2_thread(tmp_path)
        p = d / "README.md"
        p.write_text(p.read_text().replace("What this is.", ""))
        assert "## About\n\n(empty)" in v2.compose(d, "t")

    def test_memory_is_inlined_whole_and_first(self, tmp_path):
        """The one body the payload carries, ahead of anything it qualifies.

        Everything else is a line per record. Memory is inlined because a rule
        read after the work it governs has already been broken.
        """
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text(
            "## House rules\n\n"
            "- Never quote a decision id outside the workspace. [Seb, 2026-08-13]\n"
        )
        out = v2.compose(d, "t")
        assert "## Thread memory" in out
        assert "Never quote a decision id outside the workspace. [Seb, 2026-08-13]" in out
        assert out.index("## Thread memory") < out.index("## Status")

    def test_no_memory_file_means_no_section(self, tmp_path):
        """Absence is the empty case, so create writes no stub."""
        d = _v2_thread(tmp_path)
        assert not (d / "memory.md").exists()
        assert "Thread memory" not in v2.compose(d, "t")

    def test_an_emptied_memory_file_reads_as_none(self, tmp_path):
        """Pruning the last entry leaves a file. A heading over nothing would
        read as a section that failed to load."""
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("\n\n")
        assert "Thread memory" not in v2.compose(d, "t")

    def test_a_thread_worth_opening_says_nothing_about_its_size(self, tmp_path):
        """Silence is the common case, so it is what costs nothing."""
        d = _v2_thread(tmp_path)
        assert "Thread size" not in v2.compose(d, "t")

    def test_an_expensive_thread_says_what_it_costs(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("word " * 12_000)
        out = v2.compose(d, "t")
        assert out.startswith("## Thread size")
        assert "tokens per resume" in out

    def test_the_notice_survives_a_truncated_tail(self, tmp_path):
        """Ahead of memory, which is otherwise first. A warning at the end of a
        payload big enough to be cut is a warning nobody receives."""
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("word " * 12_000)
        out = v2.compose(d, "t")
        assert out.index("## Thread size") < out.index("## Thread memory")

    def test_the_figure_cannot_read_as_measured(self, tmp_path):
        """Two significant figures. It is chars divided by a constant, and the
        vendors' tokenizers disagree, so anything finer would be a claim we
        cannot make."""
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("word " * 12_000)
        found = re.search(r"~([\d,]+) tokens", v2.compose(d, "t"))
        assert found, "the notice carries no token count"
        digits = found.group(1).replace(",", "")
        assert digits[2:] == "0" * len(digits[2:]), f"reported {digits}"

    def test_payload_is_far_smaller_than_a_v1_readme(self, tmp_path):
        d = _v2_thread(tmp_path)
        for i in range(35):
            idx.add(d, "decisions", idx.Entry(f"202601{i:02d}-d", "locked", f"D{i}", f"./decisions/d{i}.md"))
        assert len(v2.compose(d, "t").split()) < 700


def test_schema_1_is_readable_but_has_no_create():
    from ai_workspace.threads import v1
    assert "create" not in v1.__all__ and not hasattr(v1, "create")


class TestStarFile:
    def test_missing_file_is_nothing_starred(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert stars.read(d) == [] and not (d / "artifacts-starred.md").exists()

    def test_round_trip(self, tmp_path):
        d = _v2_thread(tmp_path)
        s = stars.Star("20260801-guide-style", "the user asks about formatting or tone")
        stars.write(d, [s])
        assert (d / "artifacts-starred.md").read_text() == \
            "- 20260801-guide-style -- when: the user asks about formatting or tone\n"
        assert stars.read(d) == [s]

    def test_a_line_that_is_not_a_star_is_skipped(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "artifacts-starred.md").write_text(
            "- 20260101-a -- when: x\nhand-written note\n")
        assert stars.read(d) == [stars.Star("20260101-a", "x")]

    def test_an_empty_list_leaves_an_empty_file(self, tmp_path):
        d = _v2_thread(tmp_path)
        stars.write(d, [])
        assert (d / "artifacts-starred.md").read_text() == ""

    def test_unrepresentable_names_the_field(self):
        assert stars.unrepresentable(stars.Star("a", "x\ny")) is not None
        assert stars.unrepresentable(stars.Star("a b", "x")) is not None
        assert stars.unrepresentable(stars.Star("a", "fine")) is None

    @pytest.mark.parametrize("sep", ["\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"])
    def test_a_break_that_splitlines_honours_is_unrepresentable(self, sep):
        assert stars.unrepresentable(stars.Star("a", f"x{sep}y")) is not None
        assert stars.unrepresentable(stars.Star(f"a{sep}b", "x")) is not None

    def test_drop_returns_the_star_and_writes_nothing_when_absent(self, tmp_path):
        d = _v2_thread(tmp_path)
        assert stars.drop(d, "a") is None
        assert not (d / "artifacts-starred.md").exists()
        stars.write(d, [stars.Star("a", "x"), stars.Star("b", "y")])
        assert stars.drop(d, "a") == stars.Star("a", "x")
        assert stars.read(d) == [stars.Star("b", "y")]

    def test_drop_removes_every_line_for_the_id(self, tmp_path):
        d = _v2_thread(tmp_path)
        stars.write(d, [stars.Star("a", "x"), stars.Star("b", "y"), stars.Star("a", "z")])
        assert stars.drop(d, "a") == stars.Star("a", "x")
        assert stars.read(d) == [stars.Star("b", "y")]

    def test_rekey_moves_in_place_and_ignores_an_unstarred_id(self, tmp_path):
        d = _v2_thread(tmp_path)
        stars.write(d, [stars.Star("a", "x"), stars.Star("b", "y")])
        stars.rekey(d, "a", "c")
        assert stars.read(d) == [stars.Star("c", "x"), stars.Star("b", "y")]
        stars.rekey(d, "zzz", "q")
        assert stars.read(d) == [stars.Star("c", "x"), stars.Star("b", "y")]


class TestStarredInPayload:
    GUIDE = idx.Entry("20260801-guide-style", "current", "20260801-guide-style",
                      "./artifacts/20260801-guide-style.md",
                      "House style for everything written in this thread.")
    OTHER = idx.Entry("20260802-notes-other", "current", "20260802-notes-other",
                      "./artifacts/20260802-notes-other.md", "Other notes.")

    def _thread(self, tmp_path, *entries, starred=()):
        d = _v2_thread(tmp_path)
        for e in entries:
            idx.add(d, "artifacts", e)
        if starred:
            stars.write(d, list(starred))
        return d

    def test_link_description_and_trigger(self, tmp_path):
        d = self._thread(tmp_path, self.GUIDE, starred=[
            stars.Star("20260801-guide-style", "the user asks about formatting or tone")])
        out = v2.compose(d, "t")
        assert ("## Starred artifacts (1)\n\n- [20260801-guide-style](./artifacts/20260801-guide-style.md)"
                " -- House style for everything written in this thread. Read when: the user asks"
                " about formatting or tone.") in out

    def test_a_starred_artifact_leaves_the_artifacts_list(self, tmp_path):
        d = self._thread(tmp_path, self.GUIDE, self.OTHER,
                         starred=[stars.Star(self.GUIDE.id, "x")])
        out = v2.compose(d, "t")
        assert "## Artifacts (1)" in out
        assert self.GUIDE.render() not in out
        assert self.OTHER.render() in out

    def test_an_orphaned_star_shows_not_found(self, tmp_path):
        d = self._thread(tmp_path, starred=[
            stars.Star("20260415-notes-old-plan", "the user asks about the original plan")])
        out = v2.compose(d, "t")
        assert ("- 20260415-notes-old-plan (not found). Read when: the user asks about"
                " the original plan.") in out

    def test_no_description_leaves_it_out(self, tmp_path):
        bare = idx.Entry("20260803-bare", "current", "20260803-bare", "./artifacts/20260803-bare.md")
        d = self._thread(tmp_path, bare, starred=[stars.Star(bare.id, "needed!")])
        assert "- [20260803-bare](./artifacts/20260803-bare.md) -- Read when: needed!" \
            in v2.compose(d, "t")

    def test_after_memory_before_the_header(self, tmp_path):
        d = self._thread(tmp_path, self.GUIDE, starred=[stars.Star(self.GUIDE.id, "x")])
        (d / "memory.md").write_text("- a rule\n")
        out = v2.compose(d, "t")
        assert out.index("## Thread memory") < out.index("## Starred artifacts") < out.index("**Started**")

    def test_nothing_starred_means_no_section(self, tmp_path):
        d = self._thread(tmp_path, self.GUIDE)
        assert "Starred artifacts" not in v2.compose(d, "t")

    def test_an_index_with_no_star_file_renders_as_before(self, tmp_path):
        d = self._thread(tmp_path, self.GUIDE, self.OTHER)
        out = v2.compose(d, "t")
        assert "## Artifacts (2)" in out and all(e.render() in out for e in idx.read(d, "artifacts"))

    def test_sentence_adds_a_full_stop_unless_one_is_there(self):
        assert v2._sentence("a") == "a."
        assert [v2._sentence(t) for t in ("a.", "a!", "a?")] == ["a.", "a!", "a?"]


class TestMemoryBudget:
    NOTICE = "tokens and loads on every resume"

    def _over(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("word " * 6_000 + "LAST")  # 30,000 chars, about 8,600 tokens
        return d

    def test_memory_under_budget_says_nothing_about_size(self, tmp_path):
        d = _v2_thread(tmp_path)
        (d / "memory.md").write_text("A short rule. " * 50)
        assert self.NOTICE not in v2.compose(d, "t")

    def test_memory_at_the_budget_says_nothing(self):
        limit = int(v2.MEMORY_BUDGET * v2.CHARS_PER_TOKEN)
        assert v2._memory_notice(limit) == ""
        assert v2._memory_notice(limit + 1) != ""

    def test_memory_over_budget_says_its_size_right_after_the_text(self, tmp_path):
        d = self._over(tmp_path)
        out = v2.compose(d, "t")
        assert "memory.md is about ~8,600 tokens and loads on every resume." in out
        assert out.index("LAST") < out.index(self.NOTICE) < out.index("**Started**")

    def test_the_notice_gives_no_target(self, tmp_path):
        out = v2.compose(self._over(tmp_path), "t")
        line = next(ln for ln in out.splitlines() if self.NOTICE in ln)
        assert re.findall(r"\d[\d,]*", line) == ["8,600"]

    def test_resume_never_trims_memory(self, tmp_path):
        d = self._over(tmp_path)
        before = (d / "memory.md").read_bytes()
        out = v2.compose(d, "t")
        assert (d / "memory.md").read_bytes() == before and "LAST" in out


class TestEntriesInsideARule:
    """A `---` pair is skipped only when it is the legacy `windows:` block."""

    def _write(self, tmp_path, text):
        path = idx.index_path(tmp_path, "todos")
        path.write_text(text)
        return path

    def test_entries_between_rules_are_refused_not_dropped(self, tmp_path):
        path = self._write(
            tmp_path,
            "---\n- 20261101-a:started [A](./todos/a.md)\n"
            "- 20261102-b:started [B](./todos/b.md)\n---\n"
            "- 20261103-c:next [C](./todos/c.md)\n")
        with pytest.raises(idx.Unreadable) as e:
            idx.read(tmp_path, "todos")
        assert [n for n, _ in e.value.lines] == [1, 4]
        assert path.read_text().count("started") == 2

    def test_an_entry_inside_a_legacy_block_is_refused(self, tmp_path):
        self._write(
            tmp_path,
            "---\nwindows:\n  next_steps: [20261101-a]\n"
            "- 20261101-a:started [A](./todos/a.md)\n---\n")
        with pytest.raises(idx.Unreadable) as e:
            idx.read(tmp_path, "todos")
        assert [n for n, _ in e.value.lines] == [4]
