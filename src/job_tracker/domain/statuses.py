"""The application lifecycle: statuses, the groups the rules talk about, allowed changes.

Every rule that depends on "which statuses" reads its set from here, so a new status or a
changed rule is one edit.
"""

from enum import StrEnum

from .errors import InvalidTransitionError


class Status(StrEnum):
    """Where an application stands in the job search."""

    WISHLIST = "wishlist"
    APPLIED = "applied"
    SCREENING = "screening"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    GHOSTED = "ghosted"
    WITHDRAWN = "withdrawn"


# Nothing changes once an application is rejected or withdrawn.
TERMINAL_STATUSES = frozenset({Status.REJECTED, Status.WITHDRAWN})
# Everything that is still worth looking at (follow-ups, reminders).
OPEN_STATUSES = frozenset(set(Status) - TERMINAL_STATUSES)
# Statuses that do not imply the application was sent.
UNSENT_STATUSES = frozenset({Status.WISHLIST, Status.WITHDRAWN})
# Statuses that prove the company reacted to the application.
RESPONDED_STATUSES = frozenset({Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.REJECTED})
# Reaching one of these counts as getting an interview.
INTERVIEW_STATUSES = frozenset({Status.INTERVIEW, Status.OFFER})
# The next move is the company's: worth a follow-up reminder.
WAITING_STATUSES = frozenset({Status.APPLIED, Status.SCREENING, Status.INTERVIEW, Status.OFFER})
# Conversations already under way.
ACTIVE_STATUSES = frozenset({Status.SCREENING, Status.INTERVIEW, Status.OFFER})
# Statuses an application can be ghosted from (an offer is answered, not ghosted).
GHOSTABLE_STATUSES = frozenset({Status.APPLIED, Status.SCREENING, Status.INTERVIEW})
# Out of the running: nothing more is expected. No follow-ups; off the board's columns.
CLOSED_STATUSES = TERMINAL_STATUSES | {Status.GHOSTED}
# Nothing to wait for: any follow-up date is dropped.
NO_FOLLOW_UP_STATUSES = CLOSED_STATUSES
# The steps of the process, in order; an application moves forward through them.
PROCESS: tuple[Status, ...] = tuple(s for s in Status if s not in CLOSED_STATUSES)

# The only status changes allowed: forward through the process, or out of it. A wrong change
# is undone, never "fixed" by moving backwards, so that the history
# stays a true record of what happened and when.
TRANSITIONS: dict[Status, frozenset[Status]] = {
    Status.WISHLIST: frozenset(
        {Status.APPLIED, Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.WITHDRAWN}
    ),
    Status.APPLIED: frozenset(
        {
            Status.SCREENING,
            Status.INTERVIEW,
            Status.OFFER,
            Status.REJECTED,
            Status.GHOSTED,
            Status.WITHDRAWN,
        }
    ),
    Status.SCREENING: frozenset(
        {Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}
    ),
    Status.INTERVIEW: frozenset({Status.OFFER, Status.REJECTED, Status.GHOSTED, Status.WITHDRAWN}),
    # An offer ends rejected (taken back) or withdrawn (declined).
    Status.OFFER: frozenset({Status.REJECTED, Status.WITHDRAWN}),
    # A late reply brings a ghosted application back into the process.
    Status.GHOSTED: frozenset(
        {Status.SCREENING, Status.INTERVIEW, Status.OFFER, Status.REJECTED, Status.WITHDRAWN}
    ),
    Status.REJECTED: frozenset(),
    Status.WITHDRAWN: frozenset(),
}


def allowed_moves(current: Status) -> list[Status]:
    """Where an application in ``current`` may go next, in the order of the process."""
    return [status for status in Status if status in TRANSITIONS[current]]


def check_transition(app_id: int, current: Status, target: Status) -> None:
    """Raise InvalidTransitionError, with the reason and the options, unless allowed."""
    allowed = TRANSITIONS[current]
    if target is current:
        raise InvalidTransitionError(
            f"application {app_id} is already {target.value}",
            current=current,
            target=target,
            allowed=allowed,
        )
    if target in allowed:
        return
    if not allowed:
        reason = "a finished application cannot change status"
    elif target is Status.WISHLIST:
        reason = "an application cannot go back to the wishlist"
    elif current is Status.WISHLIST:
        reason = "it was never sent; mark it applied first"
    else:
        reason = "status only moves forward"
    options = ", ".join(sorted(s.value for s in allowed)) or "none"
    raise InvalidTransitionError(
        f"application {app_id} cannot go from {current.value} to {target.value}: {reason} "
        f"(allowed: {options})",
        current=current,
        target=target,
        allowed=allowed,
    )
