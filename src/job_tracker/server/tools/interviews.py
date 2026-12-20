"""Interviews: scheduling, results, what is coming up."""

from datetime import datetime
from typing import Any

from ...domain.models import InterviewChanges, InterviewKind, InterviewOutcome, NewInterview
from ...services.interviews import InterviewService
from ...services.limits import DEFAULT_UPCOMING_DAYS
from .base import ToolSet, dump


class InterviewTools(ToolSet):
    """Tools for meetings: schedule, update, what is coming up."""

    def __init__(self, interviews: InterviewService) -> None:
        self._interviews = interviews

    def schedule_interview(
        self,
        application_id: int,
        scheduled_at: datetime,
        kind: InterviewKind,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Add an interview to an application: a recruiter call, a technical round, a test
        assignment, a final round.

        scheduled_at is the start, e.g. 2026-12-22T15:00; without a timezone it is the user's
        local time. A past date records an interview that already happened. Scheduling moves
        the application forward when the meeting proves it got further: hr -> screening,
        technical, take_home or final -> interview. A follow-up is planned some days after
        the meeting unless the user set one by hand.
        """
        new = NewInterview(
            scheduled_at=scheduled_at,
            kind=kind,
            duration_minutes=duration_minutes,
            with_whom=with_whom,
            location=location,
            notes=notes,
        )
        return dump(self._interviews.schedule(application_id, new))

    def update_interview(
        self,
        interview_id: int,
        scheduled_at: datetime | None = None,
        kind: InterviewKind | None = None,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        outcome: InterviewOutcome | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Reschedule an interview, fix its details, or record how it went.

        Only the fields given change; notes replace the previous notes, so include what
        should stay. outcome: completed (it took place; only once it has started), cancelled,
        or scheduled again. The application's status is not changed here: after the result
        comes, use update_status (e.g. to offer or rejected).
        """
        changes = InterviewChanges(
            scheduled_at=scheduled_at,
            kind=kind,
            duration_minutes=duration_minutes,
            with_whom=with_whom,
            location=location,
            outcome=outcome,
            notes=notes,
        )
        return dump(self._interviews.update(interview_id, changes))

    def upcoming_interviews(self, days: int = DEFAULT_UPCOMING_DAYS) -> list[dict[str, Any]]:
        """Scheduled interviews from today through the next N days, earliest first, with the
        company and role. days=0 means today only. Times are the user's local time."""
        return [dump(i) for i in self._interviews.upcoming(days)]
