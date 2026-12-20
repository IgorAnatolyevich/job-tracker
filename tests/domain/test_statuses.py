"""The lifecycle: status groups, allowed moves and the reasons a move is refused."""

import pytest

from job_tracker.domain.errors import InvalidTransitionError
from job_tracker.domain.statuses import (
    CLOSED_STATUSES,
    OPEN_STATUSES,
    PROCESS,
    TERMINAL_STATUSES,
    TRANSITIONS,
    Status,
    allowed_moves,
    check_transition,
)


def test_status_groups_are_consistent() -> None:
    assert TERMINAL_STATUSES.isdisjoint(OPEN_STATUSES)
    assert set(Status) == TERMINAL_STATUSES | OPEN_STATUSES
    assert set(PROCESS) == set(Status) - CLOSED_STATUSES


def test_the_transition_table_covers_every_status_and_ends_only_in_finished_ones() -> None:
    assert set(TRANSITIONS) == set(Status)
    dead_ends = {s for s, targets in TRANSITIONS.items() if not targets}
    assert dead_ends == TERMINAL_STATUSES
    assert all(s not in targets for s, targets in TRANSITIONS.items())
    assert all(Status.WISHLIST not in targets for targets in TRANSITIONS.values())


def test_moves_are_listed_in_the_order_of_the_process() -> None:
    assert allowed_moves(Status.INTERVIEW) == [
        Status.OFFER,
        Status.REJECTED,
        Status.GHOSTED,
        Status.WITHDRAWN,
    ]
    assert allowed_moves(Status.REJECTED) == []


def test_an_allowed_move_passes() -> None:
    check_transition(1, Status.APPLIED, Status.SCREENING)


@pytest.mark.parametrize(
    ("current", "target", "reason"),
    [
        (Status.APPLIED, Status.APPLIED, "already applied"),
        (Status.REJECTED, Status.OFFER, "a finished application cannot change status"),
        (Status.APPLIED, Status.WISHLIST, "cannot go back to the wishlist"),
        (Status.WISHLIST, Status.REJECTED, "mark it applied first"),
        (Status.INTERVIEW, Status.SCREENING, "status only moves forward"),
    ],
)
def test_a_refused_move_says_why_and_what_is_allowed(
    current: Status, target: Status, reason: str
) -> None:
    with pytest.raises(InvalidTransitionError, match=reason) as caught:
        check_transition(7, current, target)
    assert (caught.value.current, caught.value.target) == (current, target)
    assert caught.value.allowed == TRANSITIONS[current]
