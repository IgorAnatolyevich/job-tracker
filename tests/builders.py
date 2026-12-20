"""Ready-made test data and a controllable clock, so each test says only what matters to it.

The clock starts on Friday 18 December 2026, 12:00 at UTC+2.
"""

from datetime import date, datetime, timedelta, timezone

from job_tracker.domain.applications import draft_application
from job_tracker.domain.models import (
    Application,
    ApplicationDraft,
    Interview,
    InterviewChanges,
    InterviewKind,
    InterviewOutcome,
    NewApplication,
    NewInterview,
    PostingStatus,
    StatusChange,
)
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.services.interviews import ScheduledInterview

UTC_PLUS_2 = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)
SENT_ON = date(2026, 12, 10)


class FakeClock:
    """A clock the test moves by hand, so no test depends on the real time."""

    def __init__(self, start: datetime = NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


def at(day: int, hour: int = 15, minute: int = 0) -> datetime:
    """A moment in December 2026, local time."""
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC_PLUS_2)


def application(
    status: Status = Status.APPLIED,
    follow_up_on: date | None = None,
    *,
    auto: bool = False,
    **fields: object,
) -> Application:
    """An application as storage returns it, for the pure domain rules; sent on 1 December.

    ``fields`` replaces any other field, e.g. ``id``, ``company`` or ``tags``.
    """
    stamp = datetime(2026, 12, 1, 9, 0, tzinfo=UTC_PLUS_2)
    base = Application(
        id=1,
        company="Acme",
        role="Dev",
        url=None,
        source=None,
        applied_on=date(2026, 12, 1),
        status=status,
        posting_status=PostingStatus.UNKNOWN,
        last_checked=None,
        follow_up_on=follow_up_on,
        follow_up_auto=auto,
        tags=[],
        created_at=stamp,
        updated_at=stamp,
    )
    return base.model_validate(base.model_dump() | fields)


def change(
    app_id: int, moment: datetime, from_status: Status | None, to_status: Status
) -> StatusChange:
    """One entry of the status history; ``from_status`` None is the entry made on adding."""
    return StatusChange(
        application_id=app_id, changed_at=moment, from_status=from_status, to_status=to_status
    )


def interview(
    starts: datetime,
    kind: InterviewKind = InterviewKind.TECHNICAL,
    *,
    minutes: int | None = None,
    outcome: InterviewOutcome = InterviewOutcome.SCHEDULED,
) -> Interview:
    """A meeting as storage returns it, for the pure domain rules."""
    return Interview(
        id=1,
        application_id=1,
        scheduled_at=starts,
        duration_minutes=minutes,
        kind=kind,
        with_whom=None,
        location=None,
        outcome=outcome,
        notes=None,
        created_at=starts,
        updated_at=starts,
    )


def add(
    tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **fields: object
) -> Application:
    """An application added through the service, on the wishlist unless told otherwise."""
    return tracker.applications.add(NewApplication(company=company, role=role, **fields))


def applied(
    tracker: Tracker, company: str = "Acme", role: str = "Java Dev", **fields: object
) -> Application:
    """An application sent on SENT_ON."""
    return add(tracker, company, role, applied_on=SENT_ON, **fields)


def imported(tracker: Tracker, status: Status, company: str = "Acme") -> Application:
    """An application added already answered, as from an imported list."""
    return add(tracker, company, applied_on=SENT_ON, status=status)


def draft(
    company: str = "Acme", role: str = "Senior Java Developer", **fields: object
) -> ApplicationDraft:
    """A ready-to-store draft, decided by the domain as the service would."""
    new = NewApplication(company=company, role=role, **fields)
    return draft_application(new, today=NOW.date(), follow_up_days=None)


def schedule_interview(
    tracker: Tracker, app_id: int, starts: datetime, kind: InterviewKind, **fields: object
) -> ScheduledInterview:
    """A meeting booked through the service, as the tool would."""
    new = NewInterview.model_validate({"scheduled_at": starts, "kind": kind, **fields})
    return tracker.interviews.schedule(app_id, new)


def update_interview(tracker: Tracker, interview_id: int, **fields: object) -> Interview:
    """A meeting changed through the service, as the tool would."""
    return tracker.interviews.update(interview_id, InterviewChanges.model_validate(fields))
