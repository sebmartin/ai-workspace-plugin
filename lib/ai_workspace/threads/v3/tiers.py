"""The order of todos: four tiers, held as states, in file order.

A todo is `started`, `next`, `backlog` or `parked`, and the rows are grouped in
that order, so a tier is a contiguous slice of the list. Every function here
except `grouped` expects rows grouped that way, and none changes what it is
given.

A todo that moves to an earlier tier goes to the bottom of it, and one that
moves to a later tier goes to the top. A new todo goes to the end of `started`
or `next`, and to the top of `backlog` or `parked`.
"""

from collections.abc import Sequence
from dataclasses import replace

from ai_workspace.threads.v3.refusal import Code, ThreadRefused
from ai_workspace.threads.v3.table import LIVE_STATES, Row

TIERS = LIVE_STATES["todos"]
STARTED, NEXT, BACKLOG, PARKED = TIERS

# How many todos `next` holds before a person can no longer keep it in mind.
COMFORTABLE = 5

# The forms a `place` can take.
PLACES = ("top", "end", "before:<label>", "after:<label>")


def grouped(rows: Sequence[Row]) -> list[Row]:
    """The rows by tier, keeping the order they had inside each."""
    return sorted(rows, key=lambda row: TIERS.index(row.state))


def shown(rows: Sequence[Row]) -> list[Row]:
    """What the Todos section lists: the started todos and the next ones."""
    return [row for row in rows if row.state in (STARTED, NEXT)]


def counts(rows: Sequence[Row]) -> dict[str, int]:
    """How many todos are in each tier, zeros included."""
    return {tier: sum(row.state == tier for row in rows) for tier in TIERS}


def signals(before: Sequence[Row], after: Sequence[Row]) -> tuple[int, bool]:
    """What a change says about `next`: `(next, next_empty)`.

    `next` is the number of todos in `next`, on the change that takes it past
    `COMFORTABLE`, and otherwise 0.

    `next_empty` is true on the change that leaves `next` with nothing. It stays
    false when every todo that left was started, and when the backlog is empty,
    since there is nothing to pick from.
    """
    was_next = {row.label for row in before if row.state == NEXT}
    waiting = counts(after)[NEXT]
    crossed = len(was_next) <= COMFORTABLE < waiting
    started = {row.label for row in after if row.state == STARTED}
    emptied = (
        bool(was_next)
        and not waiting
        and not was_next <= started
        and counts(after)[BACKLOG] > 0
    )
    return waiting if crossed else 0, emptied


def _bounds(rows: Sequence[Row], state: str) -> tuple[int, int]:
    """The `[start, end)` slice of a tier. An empty tier has `start == end`."""
    earlier = TIERS[: TIERS.index(state)]
    start = sum(row.state in earlier for row in rows)
    return start, start + counts(rows)[state]


def landing(rows: Sequence[Row], state: str) -> int:
    """Where a new todo with no `place` goes."""
    start, end = _bounds(rows, state)
    return end if state in (STARTED, NEXT) else start


def _parsed(place: str) -> tuple[str, str]:
    """The position and the anchor of `place`. The anchor is "" for `top` and `end`.

    Spaces around either are ignored, and so is the case of the position.
    """
    position, _, anchor = place.partition(":")
    position, anchor = position.strip().lower(), anchor.strip()
    anchored = position in ("before", "after")
    if position not in ("top", "end", "before", "after") or anchored != bool(anchor):
        raise ThreadRefused(Code.PLACE_UNKNOWN, place=place, allowed=PLACES)
    return position, anchor


def _find(rows: Sequence[Row], label: str) -> int:
    for at, row in enumerate(rows):
        if row.label == label:
            return at
    raise ThreadRefused(Code.NO_SUCH_ENTRY, label=label)


def spot(rows: Sequence[Row], place: str, tier: str) -> int:
    """The index that `place` points at inside `tier`."""
    position, anchor = _parsed(place)
    if not anchor:
        start, end = _bounds(rows, tier)
        return start if position == "top" else end
    at = _find(rows, anchor)
    if rows[at].state != tier:
        raise ThreadRefused(Code.ANCHOR_IN_OTHER_TIER, label=anchor, tier=rows[at].state)
    return at if position == "before" else at + 1


def moved(rows: Sequence[Row], label: str, state: str) -> list[Row]:
    """The rows after one todo takes a new state.

    Nothing moves if the todo has that state already or isn't in the list.
    """
    row = next((row for row in rows if row.label == label), None)
    if row is None or row.state == state:
        return list(rows)
    rest = [other for other in rows if other.label != label]
    start, end = _bounds(rest, state)
    at = end if TIERS.index(state) < TIERS.index(row.state) else start
    return [*rest[:at], replace(row, state=state), *rest[at:]]


def reordered(rows: Sequence[Row], labels: Sequence[str], place: str) -> list[Row]:
    """The rows with the named todos moved together, in the order given.

    `labels` holds at least one label and none twice. A blank `place` is `top`.
    `before` and `after` put the todos in the tier of the anchor. `top` and
    `end` leave them in their own, which they must then share.
    """
    movers = [rows[_find(rows, label)] for label in labels]
    # The place is resolved among the rows that stay, so that movers above the
    # anchor don't shift the position.
    staying = [row for row in rows if row.label not in labels]
    place = place.strip() or "top"
    _, anchor = _parsed(place)
    if anchor in labels:
        raise ThreadRefused(Code.ANCHOR_IS_MOVING, label=anchor)
    if anchor:
        tier = staying[_find(staying, anchor)].state
    elif len({row.state for row in movers}) > 1:
        raise ThreadRefused(Code.TIERS_DIFFER, tiers={row.label: row.state for row in movers})
    else:
        tier = movers[0].state
    at = spot(staying, place, tier)
    return [*staying[:at], *(replace(row, state=tier) for row in movers), *staying[at:]]
