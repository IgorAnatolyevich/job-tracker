"""Interviews: scheduling, recording how they went, and what is coming up.

A meeting can move its application forward and replan its follow-up; both go through
``ApplicationService``, which owns those fields.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from ..domain import interviews
from ..domain.errors import InvalidInputError, NotAllowedError
from ..domain.models import (
    MAX_NOTE_LENGTH,
    Application,
    Interview,
    InterviewKind,
    InterviewOutcome,
)
from ..domain.statuses import TERMINAL_STATUSES, Status
from .applications import ApplicationService
from .context import ServiceContext, localized
from .inputs import clean_text
from .limits import (
    DEFAULT_UPCOMING_DAYS,
    MAX_INTERVIEW_FIELD_LENGTH,
    MAX_INTERVIEW_MINUTES,
    MAX_UPCOMING_DAYS,
)


class InterviewWithApplication(BaseModel):
    interview: Interview
    company: str
    role: str
    status: Status = Field(description="The application's current status")


class ScheduledInterview(BaseModel):
    interview: Interview
    application: Application = Field(description="The application, after any status change")


def _check_duration(minutes: int | None) -> None:
    if minutes is not None and not 1 <= minutes <= MAX_INTERVIEW_MINUTES:
        raise InvalidInputError(f"duration_minutes must be between 1 and {MAX_INTERVIEW_MINUTES}")


class InterviewService:
    def __init__(self, ctx: ServiceContext, applications: ApplicationService) -> None:
        self._ctx = ctx
        self._storage = ctx.storage
        self._applications = applications

    @property
    def ctx(self) -> ServiceContext:
        return self._ctx

    @localized
    def schedule(
        self,
        app_id: int,
        scheduled_at: datetime,
        kind: InterviewKind,
        *,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        notes: str | None = None,
    ) -> ScheduledInterview:
        """Add a meeting to an application.

        A meeting proves how far the application got: an HR call moves it to screening, any
        other named round to interview (only ever forward). After the meeting the next move
        is the company's, so an automatic follow-up is planned for some days after it.
        """
        _check_duration(duration_minutes)
        fields = {
            "with_whom": clean_text(with_whom, "with_whom", MAX_INTERVIEW_FIELD_LENGTH),
            "location": clean_text(location, "location", MAX_INTERVIEW_FIELD_LENGTH),
            "notes": clean_text(notes, "notes", MAX_NOTE_LENGTH),
        }
        with self._storage.atomic():
            app = self._storage.get(app_id)
            if app.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {app.status.value}; a finished application gets "
                    "no new interviews"
                )
            interview = self._ctx.localize(
                self._storage.add_interview(
                    app_id,
                    scheduled_at=self._ctx.aware(scheduled_at),
                    kind=kind,
                    duration_minutes=duration_minutes,
                    now=self._ctx.now(),
                    **fields,
                )
            )
            target = interviews.status_after_scheduling(app.status, kind)
            if target is not None:
                app = self._applications.change_status(app_id, target)
            follow_up = interviews.follow_up_after_interview(
                app, interview, days=self._ctx.follow_up_days
            )
            if follow_up is not None:
                app = self._applications.plan_follow_up(app_id, follow_up)
            return ScheduledInterview(interview=interview, application=app)

    @localized
    def update(
        self,
        interview_id: int,
        *,
        scheduled_at: datetime | None = None,
        kind: InterviewKind | None = None,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        outcome: InterviewOutcome | None = None,
        notes: str | None = None,
    ) -> Interview:
        """Reschedule a meeting, fix its details, or record how it went.

        Only the fields given change. A meeting can be marked completed once it has started.
        """
        _check_duration(duration_minutes)
        changes: dict[str, object] = {}
        if scheduled_at is not None:
            changes["scheduled_at"] = self._ctx.aware(scheduled_at)
        if kind is not None:
            changes["kind"] = kind
        if duration_minutes is not None:
            changes["duration_minutes"] = duration_minutes
        for name, value, limit in (
            ("with_whom", with_whom, MAX_INTERVIEW_FIELD_LENGTH),
            ("location", location, MAX_INTERVIEW_FIELD_LENGTH),
            ("notes", notes, MAX_NOTE_LENGTH),
        ):
            if value is not None:
                changes[name] = clean_text(value, name, limit)
        if outcome is not None:
            changes["outcome"] = outcome
        if not changes:
            raise InvalidInputError("nothing to change: give at least one field")
        with self._storage.atomic():
            current = self._storage.get_interview(interview_id)
            starts = changes.get("scheduled_at", current.scheduled_at)
            now = self._ctx.now()
            started = not isinstance(starts, datetime) or starts <= now
            if outcome is InterviewOutcome.COMPLETED and not started:
                raise InvalidInputError(
                    "this interview has not started yet, so it cannot be completed; "
                    "reschedule it first if the date is wrong"
                )
            return self._ctx.localize(
                self._storage.update_interview(interview_id, changes, now=now)
            )

    @localized
    def upcoming(self, days: int = DEFAULT_UPCOMING_DAYS) -> list[InterviewWithApplication]:
        """Scheduled meetings from the start of today through the next ``days`` days."""
        if not 0 <= days <= MAX_UPCOMING_DAYS:
            raise InvalidInputError(f"days must be between 0 and {MAX_UPCOMING_DAYS}")
        today = self._ctx.today()
        found = self._storage.interviews(
            start=self._ctx.start_of(today),
            end=self._ctx.start_of(today + timedelta(days=days + 1)),
            outcomes=[InterviewOutcome.SCHEDULED],
        )
        return self._with_applications(found)

    @localized
    def next_by_application(self) -> dict[int, Interview]:
        """Each application's next scheduled meeting, counting one that is under way."""
        now = self._ctx.now()
        scheduled = self._storage.interviews(
            start=now - timedelta(minutes=MAX_INTERVIEW_MINUTES),
            outcomes=[InterviewOutcome.SCHEDULED],
        )
        upcoming: dict[int, Interview] = {}
        for iv in scheduled:  # earliest first
            if not interviews.has_ended(iv, now):
                upcoming.setdefault(iv.application_id, self._ctx.localize(iv))
        return upcoming

    @localized
    def to_record(self) -> list[InterviewWithApplication]:
        """Meetings that are over but still marked scheduled."""
        now = self._ctx.now()
        scheduled = self._storage.interviews(end=now, outcomes=[InterviewOutcome.SCHEDULED])
        return self._with_applications(interviews.needing_outcome(scheduled, now))

    def _with_applications(self, found: Sequence[Interview]) -> list[InterviewWithApplication]:
        apps = {app.id: app for app in self._storage.search(limit=None)}
        return [
            InterviewWithApplication(
                interview=self._ctx.localize(iv),
                company=apps[iv.application_id].company,
                role=apps[iv.application_id].role,
                status=apps[iv.application_id].status,
            )
            for iv in found
        ]
