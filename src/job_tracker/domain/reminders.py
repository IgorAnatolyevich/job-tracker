"""Reminders: when to follow up, and which applications have gone quiet.

Pure functions over applications and their status history, like ``analytics``; the service
decides when to call them and stores the results.
"""

from collections.abc import Iterable
from datetime import date, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, Field

from .models import Application, Interview, StatusChange
from .statuses import CLOSED_STATUSES, NO_FOLLOW_UP_STATUSES, WAITING_STATUSES, Status

DEFAULT_FOLLOW_UP_DAYS = 7
DEFAULT_QUIET_DAYS = 14


class Attention(StrEnum):
    """How much an application's silence calls for a look."""

    NONE = "none"
    QUIET = "quiet"  # no news for a while: time for a follow-up
    STALE = "stale"  # no news for long: it may be ghosting


def quiet_threshold(follow_up_days: int | None) -> int:
    """Days of silence after which an application is "quiet": when a follow-up would be due,
    and never later than "stale"."""
    return min(follow_up_days or DEFAULT_FOLLOW_UP_DAYS, DEFAULT_QUIET_DAYS)


def meeting_that_counts(status: Status, meeting: Interview | None) -> Interview | None:
    """The next meeting, unless the application is out of the running and it is a leftover."""
    return None if status in CLOSED_STATUSES else meeting


def waiting_on_company(status: Status, *, interview_booked: bool) -> bool:
    """The next move is the company's and no meeting is booked: the days are silence."""
    return status in WAITING_STATUSES and not interview_booked


def attention(
    status: Status,
    quiet_days: int,
    *,
    interview_booked: bool,
    quiet_after: int,
    stale_after: int = DEFAULT_QUIET_DAYS,
) -> Attention:
    """Silence only counts while the next move is the company's.

    A booked interview is not silence, whatever the date of the last status change; the
    wishlist and closed applications wait for nobody.
    """
    if not waiting_on_company(status, interview_booked=interview_booked):
        return Attention.NONE
    if quiet_days >= stale_after:
        return Attention.STALE
    if quiet_days >= min(quiet_after, stale_after):
        return Attention.QUIET
    return Attention.NONE


class QuietApplication(BaseModel):
    """An application with the days since its last news."""

    application: Application
    last_activity: date = Field(
        description="Last recorded status change, or the application date if none since"
    )
    quiet_days: int = Field(description="Days since last_activity")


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


def _last_changes(history: Iterable[StatusChange]) -> dict[int, datetime]:
    """When each application last changed status, leaving out the entry made on adding it."""
    last: dict[int, datetime] = {}
    for change in history:
        if change.from_status is None:
            continue
        seen = last.get(change.application_id)
        if seen is None or change.changed_at > seen:
            last[change.application_id] = change.changed_at
    return last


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
    last_change = _last_changes(history)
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
