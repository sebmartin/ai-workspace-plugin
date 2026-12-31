"""Listing, starring, unstarring and changing artifacts."""

from datetime import date
from pathlib import Path

import pytest
from ai_workspace.threads.v3 import find_label
from ai_workspace.threads.v3.artifacts import (
    change_artifact,
    list_artifact,
    star_artifact,
    unstar_artifact,
)
from ai_workspace.threads.v3.table import INDEX_FILES, Row, parse
from ai_workspace.threads.v3.thread import Thread

ADDED = date(2026, 12, 20)


def rows_in(folder: Path, name: str) -> list[Row]:
    file = next(file for file in INDEX_FILES if file.name == name)
    return list(parse(file, (folder / name).read_text()).rows)


def place_of(thread: Thread, label: str) -> str:
    return find_label(thread, label).place


def test_a_file_a_folder_and_a_json_file_can_be_listed(thread, folder, put, writes):
    put("artifacts/plan.md", "# Plan\n")
    put("artifacts/report/index.html", "<p>x</p>\n")
    put("artifacts/data.json", "{}\n")
    file = list_artifact(thread, "artifacts/plan.md", "The plan", "Next steps.", added=ADDED)
    folder_done = list_artifact(thread, "./artifacts/report", "Report")
    json_done = list_artifact(thread, "artifacts/data.json", "Data", added=ADDED)

    assert [entry.row for entry in file.entries] == [
        Row("A1", "The plan", "./artifacts/plan.md", description="Next steps.", added="2026-12-20")
    ]
    assert folder_done.entries[0].row.link == "./artifacts/report"
    assert folder_done.entries[0].row.title == "Report"
    assert json_done.entries[0].row.link == "./artifacts/data.json"
    assert [row.label for row in rows_in(folder, "artifacts-index.md")] == ["A1", "A2", "A3"]
    assert writes == ["artifacts-index.md"] * 3


def test_a_new_row_goes_to_the_bottom_of_the_index(thread, folder, put):
    put("artifacts/one.md", "x\n")
    put("artifacts/two.md", "y\n")
    list_artifact(thread, "artifacts/two.md", "Two")
    list_artifact(thread, "artifacts/one.md", "One")
    assert [row.title for row in rows_in(folder, "artifacts-index.md")] == ["Two", "One"]


def test_an_empty_folder_is_missing(thread, folder, put, refused):
    (folder / "artifacts" / "empty").mkdir(parents=True)
    with refused("MISSING"):
        list_artifact(thread, "artifacts/empty", "Empty")


def test_starring_moves_the_row_to_the_starred_file(thread, folder, put, writes):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan", "Next steps.", added=ADDED)
    writes.clear()
    done = star_artifact(thread, "A1", "when planning the next sprint")

    assert writes == ["artifacts-starred.md", "artifacts-index.md"]
    assert done.entries[0].place == "starred"
    assert rows_in(folder, "artifacts-index.md") == []
    assert rows_in(folder, "artifacts-starred.md") == [
        Row(
            "A1",
            "The plan",
            "./artifacts/plan.md",
            description="Next steps.",
            read_when="when planning the next sprint",
            added="2026-12-20",
        )
    ]


def test_unstarring_puts_the_row_at_the_bottom_and_drops_read_when(thread, folder, put, writes):
    put("artifacts/one.md", "x\n")
    put("artifacts/two.md", "y\n")
    list_artifact(thread, "artifacts/one.md", "One", "First.", added=ADDED)
    list_artifact(thread, "artifacts/two.md", "Two")
    star_artifact(thread, "A1", "always")
    writes.clear()
    done = unstar_artifact(thread, "A1")

    assert writes == ["artifacts-index.md", "artifacts-starred.md"]
    assert done.entries[0].place == "live"
    assert [row.label for row in rows_in(folder, "artifacts-index.md")] == ["A2", "A1"]
    assert rows_in(folder, "artifacts-starred.md") == []
    assert rows_in(folder, "artifacts-index.md")[-1] == Row(
        "A1", "One", "./artifacts/one.md", description="First.", added="2026-12-20"
    )


def test_starring_again_replaces_the_read_when_text(thread, folder, put):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    star_artifact(thread, "A1", "first")
    star_artifact(thread, "A1", "second")
    [row] = rows_in(folder, "artifacts-starred.md")
    assert row.read_when == "second"


def test_unstarring_one_that_is_not_starred_is_refused(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    with refused("NOT_STARRED") as info:
        unstar_artifact(thread, "A1")
    assert info.value.details == {"label": "A1"}


def test_a_failed_star_is_in_both_files_and_repeating_it_finishes(thread, folder, put, fail_write):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    fail_write("artifacts-index.md")
    with pytest.raises(OSError):
        star_artifact(thread, "A1", "when planning")
    assert [row.label for row in rows_in(folder, "artifacts-starred.md")] == ["A1"]
    assert [row.label for row in rows_in(folder, "artifacts-index.md")] == ["A1"]
    assert place_of(thread, "A1") == "starred"

    star_artifact(thread, "A1", "when planning")
    assert [row.label for row in rows_in(folder, "artifacts-starred.md")] == ["A1"]
    assert rows_in(folder, "artifacts-index.md") == []


def test_a_failed_unstar_is_in_both_files_and_repeating_it_finishes(
    thread, folder, put, fail_write
):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    star_artifact(thread, "A1", "when planning")
    fail_write("artifacts-starred.md")
    with pytest.raises(OSError):
        unstar_artifact(thread, "A1")
    assert [row.label for row in rows_in(folder, "artifacts-index.md")] == ["A1"]
    assert [row.label for row in rows_in(folder, "artifacts-starred.md")] == ["A1"]
    assert place_of(thread, "A1") == "starred"

    unstar_artifact(thread, "A1")
    assert [row.label for row in rows_in(folder, "artifacts-index.md")] == ["A1"]
    assert rows_in(folder, "artifacts-starred.md") == []


def test_a_description_of_200_characters_is_accepted(thread, folder, put):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan", "d" * 200)
    assert rows_in(folder, "artifacts-index.md")[0].description == "d" * 200


def test_a_description_of_201_characters_is_refused(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    with refused("DESCRIPTION_TOO_LONG") as info:
        list_artifact(thread, "artifacts/plan.md", "The plan", "d" * 201)
    assert info.value.details == {"limit": 200}


def test_a_description_with_a_line_break_is_unrepresentable(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    with refused("UNREPRESENTABLE") as info:
        list_artifact(thread, "artifacts/plan.md", "The plan", "one\ntwo")
    assert info.value.details["field"] == "description"


def test_read_when_that_is_empty_is_refused(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    with refused("WHEN_EMPTY"):
        star_artifact(thread, "A1", "   ")


def test_read_when_of_201_characters_is_refused(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    with refused("WHEN_TOO_LONG") as info:
        star_artifact(thread, "A1", "w" * 201)
    assert info.value.details == {"limit": 200}


def test_read_when_with_a_line_break_is_unrepresentable(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    with refused("UNREPRESENTABLE") as info:
        star_artifact(thread, "A1", "one\ntwo")
    assert info.value.details["field"] == "read_when"


def test_changing_a_starred_artifact_writes_only_the_starred_file(thread, folder, put, writes):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan", "Old.")
    star_artifact(thread, "A1", "old text")
    writes.clear()
    done = change_artifact(thread, "A1", description="New.", read_when="new text")

    assert writes == ["artifacts-starred.md"]
    assert done.entries[0].row.read_when == "new text"
    assert rows_in(folder, "artifacts-starred.md")[0].description == "New."


def test_changing_a_live_artifact_writes_only_the_live_file(thread, folder, put, writes):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan", "Old.")
    writes.clear()
    change_artifact(thread, "A1", description="New.")
    assert writes == ["artifacts-index.md"]
    assert rows_in(folder, "artifacts-index.md")[0].description == "New."


def test_read_when_on_an_artifact_that_is_not_starred_is_refused(thread, folder, put, refused):
    put("artifacts/plan.md", "x\n")
    list_artifact(thread, "artifacts/plan.md", "The plan")
    with refused("NOT_STARRED"):
        change_artifact(thread, "A1", read_when="when")


def test_a_retired_artifact_is_no_such_entry_for_every_change(thread, folder, put, seed, refused):
    seed(
        "artifacts-retired.md",
        Row("A1", "Old", "./artifacts/old.md", state="superseded", added="2026-01-01"),
    )
    put("artifacts/old.md", "x\n")
    with refused("NO_SUCH_ENTRY"):
        star_artifact(thread, "A1", "when")
    with refused("NO_SUCH_ENTRY"):
        unstar_artifact(thread, "A1")
    with refused("NO_SUCH_ENTRY"):
        change_artifact(thread, "A1", description="New.")


def test_a_label_held_by_two_artifacts_is_refused_and_loses_no_row(thread, folder, put, refused):
    put("artifacts/x.md", "x\n")
    put("artifacts/y.md", "y\n")
    list_artifact(thread, "artifacts/x.md", "X")
    star_artifact(thread, "A1", "when x")
    list_artifact(thread, "artifacts/y.md", "Y")
    # Two clones each listed an artifact, so the label A1 is in both files.
    index = folder / "artifacts-index.md"
    index.write_text(index.read_text().replace("A2", "A1"))
    starred_before = (folder / "artifacts-starred.md").read_text()
    index_before = index.read_text()

    with refused("LABEL_CONFLICT"):
        star_artifact(thread, "A1", "new")
    with refused("LABEL_CONFLICT"):
        unstar_artifact(thread, "A1")
    with refused("LABEL_CONFLICT"):
        change_artifact(thread, "A1", description="changed")

    assert (folder / "artifacts-starred.md").read_text() == starred_before
    assert index.read_text() == index_before
