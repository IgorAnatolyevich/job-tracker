"""Reminders: when to follow up, and which applications have gone quiet.

Pure functions over applications and their status history, like ``analytics``; the service
decides when to call them and stores the results.
"""

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from pydantic import BaseModel, Field

from .models import Application, InterviewWithApplication, StatusChange
from .statuses import NO_FOLLOW_UP_STATUSES, WAITING_STATUSES, Status

DEFAULT_FOLLOW_UP_DAYS = 7
DEFAULT_QUIET_DAYS = 14


class QuietApplication(BaseModel):
    application: Application
    last_activity: date = Field(
        description="Last recorded status change, or the application date if none since"
    )
    quiet_days: int = Field(description="Days since last_activity")


class SkippedId(BaseModel):
    id: int
    reason: str


class GhostResult(BaseModel):
    marked: list[Application]
    skipped: list[SkippedId]


class DailySummary(BaseModel):
    today: date
    interviews_soon: list[InterviewWithApplication] = Field(
        description="Scheduled interviews today and tomorrow, earliest first"
    )
    interviews_to_record: list[InterviewWithApplication] = Field(
        description="Interviews that are over but have no outcome yet: ask how they went"
    )
    follow_ups_due: list[Application] = Field(
        description="Open applications whose follow-up date is today or overdue"
    )
    active: list[QuietApplication] = Field(
        description="Screening, interview or offer: conversations under way, quietest first"
    )
    going_quiet: list[QuietApplication] = Field(
        description="Applied, screening or interview with no news for quiet_days or more; "
        "candidates for mark_ghosted"
    )
    waiting_for_reply: int = Field(description="Applications in 'applied'")
    quiet_days: int


def initial_follow_up(
    status: Status, applied_on: date | None, *, today: date, days: int | None
) -> date | None:
    """Automatic follow-up for a new application, or None when there is nothing to plan.

    A freshly sent application is followed up counting from its application date; one added
    in a later stage, from today.
    """
    if days is None or status not in WAITING_STATUSES:
        return None
    base = applied_on if status is Status.APPLIED and applied_on else today
    return base + timedelta(days=days)


def follow_up_after_change(
    app: Application, *, today: date, days: int | None
) -> tuple[date | None, bool]:
    """The (follow-up date, is automatic) an application should have in its current status.

    A date the user set by hand is kept, unless the application is finished or ghosted: then
    there is nothing to wait for and any date is dropped. An automatic date is replanned from
    today while the company is expected to answer, and dropped otherwise.
    """
    if app.status in NO_FOLLOW_UP_STATUSES:
        return None, False
    if app.follow_up_on is not None and not app.follow_up_auto:
        return app.follow_up_on, False
    if days is None or app.status not in WAITING_STATUSES:
        return None, False
    return today + timedelta(days=days), True


def quiet_applications(
    applications: Iterable[Application],
    history: Iterable[StatusChange],
    *,
    now: datetime,
    min_days: int = 0,
) -> list[QuietApplication]:
    """Applications by days since their last news, quietest first.

    Last news is the latest recorded status change. The entry written when an application is
    added does not count: an application imported a week after it was sent has been quiet
    since the application date, not since the import.
    """
    tz = now.tzinfo
    last_change: dict[int, datetime] = {}
    for change in history:
        if change.from_status is None:
            continue
        seen = last_change.get(change.application_id)
        if seen is None or change.changed_at > seen:
            last_change[change.application_id] = change.changed_at
    found = []
    for app in applications:
        changed = last_change.get(app.id)
        if changed is not None:
            last = changed.astimezone(tz).date()
        else:
            last = app.applied_on or app.created_at.astimezone(tz).date()
        quiet_days = (now.date() - last).days
        if quiet_days >= min_days:
            found.append(
                QuietApplication(application=app, last_activity=last, quiet_days=quiet_days)
            )
    return sorted(found, key=lambda q: (-q.quiet_days, q.application.id))
