"""The order rules of todos, on lists of rows."""

import pytest
from ai_workspace.threads.v3.refusal import ThreadRefused
from ai_workspace.threads.v3.table import LIVE_STATES, Row
from ai_workspace.threads.v3.tiers import (
    BACKLOG,
    COMFORTABLE,
    NEXT,
    PARKED,
    PLACES,
    STARTED,
    TIERS,
    counts,
    grouped,
    landing,
    moved,
    reordered,
    shown,
    signals,
    spot,
)


def rows(*specs):
    """Rows from "label:state" specs."""
    pairs = [spec.split(":") for spec in specs]
    return [Row(label, label, f"./todos/{label}.md", state=state) for label, state in pairs]


def marks(found):
    return [f"{row.label}:{row.state}" for row in found]


def added(found, state):
    """The labels after a new todo T9 lands in `state` with no place."""
    at = landing(found, state)
    return [row.label for row in [*found[:at], *rows(f"T9:{state}"), *found[at:]]]


MIXED = ("T1:started", "T2:next", "T3:next", "T4:backlog", "T5:parked")


def refusal(call):
    with pytest.raises(ThreadRefused) as info:
        call()
    return info.value.code, info.value.details


def test_the_tiers_are_the_live_states_of_a_todo():
    assert TIERS == (STARTED, NEXT, BACKLOG, PARKED) == LIVE_STATES["todos"]
    assert COMFORTABLE == 5


def test_grouping_is_by_tier_and_keeps_the_order_inside_one():
    mixed = rows("T1:parked", "T2:next", "T3:started", "T4:next")
    assert [row.label for row in grouped(mixed)] == ["T3", "T2", "T4", "T1"]


def test_shown_and_counts():
    found = rows(*MIXED)
    assert [row.label for row in shown(found)] == ["T1", "T2", "T3"]
    assert counts(found) == {"started": 1, "next": 2, "backlog": 1, "parked": 1}
    assert counts([]) == {"started": 0, "next": 0, "backlog": 0, "parked": 0}


@pytest.mark.parametrize(("state", "order"), [
    (STARTED, ["T1", "T9", "T2", "T3", "T4", "T5"]),
    (NEXT, ["T1", "T2", "T3", "T9", "T4", "T5"]),
    (BACKLOG, ["T1", "T2", "T3", "T9", "T4", "T5"]),
    (PARKED, ["T1", "T2", "T3", "T4", "T9", "T5"]),
])
def test_where_a_new_todo_lands(state, order):
    assert added(rows(*MIXED), state) == order


def test_moving_to_an_earlier_tier_goes_to_the_bottom_of_it():
    before = rows(*MIXED)
    assert marks(moved(before, "T4", NEXT)) == [
        "T1:started", "T2:next", "T3:next", "T4:next", "T5:parked"]
    assert marks(before) == list(MIXED)


def test_moving_to_a_later_tier_goes_to_the_top_of_it():
    assert marks(moved(rows(*MIXED), "T1", BACKLOG)) == [
        "T2:next", "T3:next", "T1:backlog", "T4:backlog", "T5:parked"]


def test_moving_to_the_same_tier_changes_nothing():
    assert marks(moved(rows(*MIXED), "T2", NEXT)) == list(MIXED)


@pytest.mark.parametrize(("place", "at"), [
    ("top", 1), ("end", 3), ("before:T3", 2), (" After: T3 ", 3),
])
def test_a_place_is_a_position_in_its_tier(place, at):
    assert spot(rows(*MIXED), place, NEXT) == at


@pytest.mark.parametrize("place", ["middle", "before:", "top:T1", ""])
def test_a_malformed_place(place):
    assert refusal(lambda: spot(rows(*MIXED), place, NEXT)) == (
        "PLACE_UNKNOWN", {"place": place, "allowed": PLACES})


def test_an_anchor_that_is_missing_or_in_another_tier():
    assert refusal(lambda: spot(rows(*MIXED), "after:T99", NEXT)) == (
        "NO_SUCH_ENTRY", {"label": "T99"})
    assert refusal(lambda: spot(rows(*MIXED), "after:T4", NEXT)) == (
        "ANCHOR_IN_OTHER_TIER", {"label": "T4", "tier": "backlog"})


def test_an_anchored_order_takes_the_anchors_tier():
    before = rows(*MIXED)
    assert marks(reordered(before, ["T5", "T1"], "before:T4")) == [
        "T2:next", "T3:next", "T5:backlog", "T1:backlog", "T4:backlog"]
    assert marks(before) == list(MIXED)


def test_an_anchor_is_resolved_without_the_todos_that_move():
    assert marks(reordered(rows(*MIXED), ["T2"], "after:T3")) == [
        "T1:started", "T3:next", "T2:next", "T4:backlog", "T5:parked"]


@pytest.mark.parametrize(("place", "order"), [
    ("", ["T1", "T3", "T2", "T4", "T5"]),
    ("top", ["T1", "T3", "T2", "T4", "T5"]),
    ("end", ["T1", "T3", "T2", "T4", "T5"]),
])
def test_top_and_end_stay_in_the_movers_tier(place, order):
    labels = ["T3", "T2"] if place == "end" else ["T3"]
    assert [row.label for row in reordered(rows(*MIXED), labels, place)] == order


def test_what_an_order_refuses():
    found = rows(*MIXED)
    assert refusal(lambda: reordered(found, ["T2", "T3"], "after:T3")) == (
        "ANCHOR_IS_MOVING", {"label": "T3"})
    assert refusal(lambda: reordered(found, ["T2", "T4"], "top")) == (
        "TIERS_DIFFER", {"tiers": {"T2": "next", "T4": "backlog"}})
    assert refusal(lambda: reordered(found, ["T2", "T99"], "top")) == (
        "NO_SUCH_ENTRY", {"label": "T99"})
    assert refusal(lambda: reordered(found, ["T2"], "before:T99")) == (
        "NO_SUCH_ENTRY", {"label": "T99"})
    assert refusal(lambda: reordered(found, ["T2"], "middle")) == (
        "PLACE_UNKNOWN", {"place": "middle", "allowed": PLACES})


def queue(count, *rest):
    return rows(*(f"T{n}:next" for n in range(1, count + 1)), *rest)


def test_next_is_reported_only_on_the_change_that_takes_it_past_five():
    assert signals(queue(4), queue(5)) == (0, False)
    assert signals(queue(5), queue(6)) == (6, False)
    assert signals(queue(6), queue(7)) == (0, False)


@pytest.mark.parametrize(("after", "empty"), [
    (("T1:backlog", "T2:backlog"), True),
    (("T2:backlog",), True),
    (("T1:started", "T2:backlog"), False),
    (("T1:parked",), False),
])
def test_an_emptied_next_is_reported(after, empty):
    assert signals(rows("T1:next", "T2:backlog"), rows(*after)) == (0, empty)


def test_a_next_that_was_already_empty_is_not_reported():
    assert signals(rows("T2:backlog"), rows("T2:backlog", "T3:backlog")) == (0, False)
