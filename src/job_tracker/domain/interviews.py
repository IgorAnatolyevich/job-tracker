"""Interview rules as pure functions: which meetings may be added or completed, what a
meeting says about the application's stage, when to follow up after it, and which meetings
still need their outcome recorded."""

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from .errors import InvalidInputError, NotAllowedError
from .limits import MAX_INTERVIEW_MINUTES
from .models import Application, Interview, InterviewKind, InterviewOutcome
from .statuses import PROCESS, TERMINAL_STATUSES, TRANSITIONS, Status

# How far along the process each status is; ghosted sits where it left off at the earliest.
_STAGE = {status: step for step, status in enumerate(PROCESS)}
_STAGE[Status.GHOSTED] = _STAGE[Status.APPLIED]

# The status a meeting of this kind proves the application has reached.
_KIND_STAGE = {
    InterviewKind.HR: Status.SCREENING,
    InterviewKind.TECHNICAL: Status.INTERVIEW,
    InterviewKind.TAKE_HOME: Status.INTERVIEW,
    InterviewKind.FINAL: Status.INTERVIEW,
}

# Assumed length when none is given, to tell whether a meeting is over.
DEFAULT_DURATION = timedelta(hours=1)


def check_duration(minutes: int | None) -> None:
    if minutes is not None and not 1 <= minutes <= MAX_INTERVIEW_MINUTES:
        raise InvalidInputError(f"duration_minutes must be between 1 and {MAX_INTERVIEW_MINUTES}")


def check_can_schedule(app: Application) -> None:
    """A finished application gets no new meetings."""
    if app.status in TERMINAL_STATUSES:
        raise NotAllowedError(
            f"application {app.id} is {app.status.value}; a finished application gets no new "
            "interviews"
        )


def check_can_complete(starts: datetime, now: datetime) -> None:
    """A meeting can be recorded as completed only once it has started."""
    if starts > now:
        raise InvalidInputError(
            "this interview has not started yet, so it cannot be completed; "
            "reschedule it first if the date is wrong"
        )


def status_after_scheduling(current: Status, kind: InterviewKind) -> Status | None:
    """The status to move to because this meeting was scheduled, or None to stay.

    An HR call means screening; any other named round means interview. The status only ever
    moves forward, and only along an allowed transition.
    """
    target = _KIND_STAGE.get(kind)
    if target is None or current not in _STAGE:
        return None
    if _STAGE[target] <= _STAGE[current] or target not in TRANSITIONS[current]:
        return None
    return target


def follow_up_after_interview(
    app: Application, interview: Interview, *, days: int | None
) -> date | None:
    """A later automatic follow-up: ``days`` after the meeting, or None to keep the current one.

    After a meeting the next move is the company's. A date set by hand is never moved, and
    an automatic one only moves later.
    """
    if days is None or interview.outcome is InterviewOutcome.CANCELLED:
        return None
    if app.follow_up_on is not None and not app.follow_up_auto:
        return None
    planned = interview.scheduled_at.date() + timedelta(days=days)
    if app.follow_up_on is not None and app.follow_up_on >= planned:
        return None
    return planned


def has_ended(interview: Interview, now: datetime) -> bool:
    length = (
        timedelta(minutes=interview.duration_minutes)
        if interview.duration_minutes
        else DEFAULT_DURATION
    )
    return interview.scheduled_at + length <= now


def needing_outcome(interviews: Iterable[Interview], now: datetime) -> list[Interview]:
    """Meetings that are over but still marked scheduled: ask how they went."""
    return [
        meeting
        for meeting in interviews
        if meeting.outcome is InterviewOutcome.SCHEDULED and has_ended(meeting, now)
    ]
