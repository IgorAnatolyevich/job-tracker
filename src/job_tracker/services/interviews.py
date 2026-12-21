"""Interviews: scheduling, recording how they went, and what is coming up.

A meeting can move its application forward and replan its follow-up; both go through
``ApplicationService``, which owns those fields.
"""

from collections.abc import Sequence
from datetime import timedelta

from pydantic import BaseModel, Field

from ..domain import interviews
from ..domain.errors import InvalidInputError
from ..domain.limits import MAX_INTERVIEW_MINUTES
from ..domain.models import (
    Application,
    Interview,
    InterviewChanges,
    InterviewOutcome,
    NewInterview,
)
from ..domain.statuses import Status
from .applications import ApplicationService
from .context import Service, ServiceContext, localized
from .limits import DEFAULT_UPCOMING_DAYS, MAX_UPCOMING_DAYS


class InterviewWithApplication(BaseModel):
    """A meeting with the company, role and status of its application."""

    interview: Interview
    company: str
    role: str
    status: Status = Field(description="The application's current status")


class ScheduledInterview(BaseModel):
    """A meeting just booked, and its application after any move it caused."""

    interview: Interview
    application: Application = Field(description="The application, after any status change")


class InterviewService(Service):
    """Meetings: scheduling, recording how they went, what is coming up."""

    def __init__(self, ctx: ServiceContext, applications: ApplicationService) -> None:
        super().__init__(ctx)
        self._applications = applications

    @localized
    def schedule(self, app_id: int, new: NewInterview) -> ScheduledInterview:
        """Add a meeting to an application.

        A meeting proves how far the application got: an HR call moves it to screening, any
        other named round to interview (only ever forward). After the meeting the next move
        is the company's, so an automatic follow-up is planned for some days after it.
        """
        new = new.model_copy(update={"scheduled_at": self._ctx.aware(new.scheduled_at)})
        with self._storage.atomic():
            app = self._storage.applications.get(app_id)
            interviews.check_can_schedule(app)
            interview = self._storage.interviews.add(app_id, new, now=self._ctx.now())
            # the follow-up counts days from the meeting's local date
            app = self._move_on_after(app, self._ctx.localize(interview))
            return ScheduledInterview(interview=interview, application=app)

    def _move_on_after(self, app: Application, interview: Interview) -> Application:
        """Move the application as far as the meeting proves, and plan a follow-up after it."""
        target = interviews.status_after_scheduling(app.status, interview.kind)
        if target is not None:
            app = self._applications.change_status(app.id, target)
        follow_up = interviews.follow_up_after_interview(
            app, interview, days=self._ctx.follow_up_days
        )
        if follow_up is not None:
            app = self._applications.plan_follow_up(app.id, follow_up)
        return app

    @localized
    def update(self, interview_id: int, changes: InterviewChanges) -> Interview:
        """Reschedule a meeting, fix its details, or record how it went.

        Only the fields given change. A meeting can be marked completed once it has started.
        """
        if changes.scheduled_at is not None:
            aware = self._ctx.aware(changes.scheduled_at)
            changes = changes.model_copy(update={"scheduled_at": aware})
        with self._storage.atomic():
            now = self._ctx.now()
            if changes.outcome is InterviewOutcome.COMPLETED:
                current = self._storage.interviews.get(interview_id)
                interviews.check_can_complete(changes.scheduled_at or current.scheduled_at, now)
            return self._storage.interviews.update(interview_id, changes, now=now)

    @localized
    def upcoming(self, days: int = DEFAULT_UPCOMING_DAYS) -> list[InterviewWithApplication]:
        """Scheduled meetings from the start of today through the next ``days`` days."""
        if not 0 <= days <= MAX_UPCOMING_DAYS:
            raise InvalidInputError(f"days must be between 0 and {MAX_UPCOMING_DAYS}")
        today = self._ctx.today()
        found = self._storage.interviews.find(
            start=self._ctx.start_of(today),
            end=self._ctx.start_of(today + timedelta(days=days + 1)),
            outcomes=[InterviewOutcome.SCHEDULED],
        )
        return self._with_applications(found)

    @localized
    def next_by_application(self) -> dict[int, Interview]:
        """Each application's next scheduled meeting, counting one that is under way."""
        now = self._ctx.now()
        scheduled = self._storage.interviews.find(
            start=now - timedelta(minutes=MAX_INTERVIEW_MINUTES),
            outcomes=[InterviewOutcome.SCHEDULED],
        )
        upcoming: dict[int, Interview] = {}
        for meeting in scheduled:  # earliest first
            if not interviews.has_ended(meeting, now):
                upcoming.setdefault(meeting.application_id, meeting)
        return upcoming

    @localized
    def to_record(self) -> list[InterviewWithApplication]:
        """Meetings that are over but still marked scheduled."""
        now = self._ctx.now()
        scheduled = self._storage.interviews.find(end=now, outcomes=[InterviewOutcome.SCHEDULED])
        return self._with_applications(interviews.needing_outcome(scheduled, now))

    def _with_applications(self, found: Sequence[Interview]) -> list[InterviewWithApplication]:
        apps = self._storage.applications.by_ids({meeting.application_id for meeting in found})
        return [
            InterviewWithApplication(
                interview=meeting,
                company=apps[meeting.application_id].company,
                role=apps[meeting.application_id].role,
                status=apps[meeting.application_id].status,
            )
            for meeting in found
        ]
