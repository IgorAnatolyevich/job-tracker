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
    MAX_INTERVIEW_FIELD_LENGTH,
    MAX_INTERVIEW_MINUTES,
    MAX_NOTE_LENGTH,
    Application,
    Interview,
    InterviewKind,
    InterviewOutcome,
)
from ..domain.statuses import TERMINAL_STATUSES, Status
from .applications import ApplicationService
from .context import Service, ServiceContext, localized
from .inputs import clean_text
from .limits import DEFAULT_UPCOMING_DAYS, MAX_UPCOMING_DAYS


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


def _check_started(starts: datetime, now: datetime) -> None:
    """A meeting can be recorded as completed only once it has started."""
    if starts > now:
        raise InvalidInputError(
            "this interview has not started yet, so it cannot be completed; "
            "reschedule it first if the date is wrong"
        )


def _cleaned_texts(**values: str | None) -> dict[str, str | None]:
    """The free-text fields of a meeting, checked and trimmed; notes may be longer."""
    return {
        name: clean_text(
            value, name, MAX_NOTE_LENGTH if name == "notes" else MAX_INTERVIEW_FIELD_LENGTH
        )
        for name, value in values.items()
    }


class InterviewService(Service):
    """Meetings: scheduling, recording how they went, what is coming up."""

    def __init__(self, ctx: ServiceContext, applications: ApplicationService) -> None:
        super().__init__(ctx)
        self._applications = applications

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
        texts = _cleaned_texts(with_whom=with_whom, location=location, notes=notes)
        with self._storage.atomic():
            app = self._storage.applications.get(app_id)
            if app.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {app.status.value}; a finished application gets "
                    "no new interviews"
                )
            interview = self._storage.interviews.add(
                app_id,
                scheduled_at=self._ctx.aware(scheduled_at),
                kind=kind,
                duration_minutes=duration_minutes,
                now=self._ctx.now(),
                **texts,
            )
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
        starts = self._ctx.aware(scheduled_at) if scheduled_at is not None else None
        fields = {
            "scheduled_at": starts,
            "kind": kind,
            "duration_minutes": duration_minutes,
            "outcome": outcome,
        }
        texts = {"with_whom": with_whom, "location": location, "notes": notes}
        changes: dict[str, object] = {
            name: value for name, value in fields.items() if value is not None
        }
        # A blank text is a change too: it clears the field.
        changes |= _cleaned_texts(
            **{name: text for name, text in texts.items() if text is not None}
        )
        if not changes:
            raise InvalidInputError("nothing to change: give at least one field")
        with self._storage.atomic():
            now = self._ctx.now()
            if outcome is InterviewOutcome.COMPLETED:
                current = self._storage.interviews.get(interview_id)
                _check_started(starts or current.scheduled_at, now)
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
        for iv in scheduled:  # earliest first
            if not interviews.has_ended(iv, now):
                upcoming.setdefault(iv.application_id, iv)
        return upcoming

    @localized
    def to_record(self) -> list[InterviewWithApplication]:
        """Meetings that are over but still marked scheduled."""
        now = self._ctx.now()
        scheduled = self._storage.interviews.find(end=now, outcomes=[InterviewOutcome.SCHEDULED])
        return self._with_applications(interviews.needing_outcome(scheduled, now))

    def _with_applications(self, found: Sequence[Interview]) -> list[InterviewWithApplication]:
        apps = {app.id: app for app in self._storage.applications.search(limit=None)}
        return [
            InterviewWithApplication(
                interview=iv,
                company=apps[iv.application_id].company,
                role=apps[iv.application_id].role,
                status=apps[iv.application_id].status,
            )
            for iv in found
        ]
