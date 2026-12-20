"""Response analytics: where applications get answers, and how fast.

Pure functions over applications and their status history, so the rules are easy to test.
Only sent applications (those with an application date) are counted.

Timing comes from the status history, which records when a change was *entered*, not when it
happened. Two consequences:

- Entries imported straight into a later status (history starts at that status) count as
  replies, but say nothing about timing, so they are left out of every duration.
- The time spent in ``applied`` starts at the application date, which is real even for
  imported entries.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum
from itertools import pairwise
from statistics import median

from pydantic import BaseModel, Field

from .models import Application, Interview, InterviewOutcome, StatusChange
from .statuses import INTERVIEW_STATUSES, RESPONDED_STATUSES, Status

NO_SOURCE = "none"
# The stage of a rejection imported as already rejected.
UNKNOWN_STAGE = "unknown"


class Period(StrEnum):
    """How applications are grouped in time: by the week or the month they were sent."""

    WEEK = "week"
    MONTH = "month"


@dataclass(frozen=True)
class AnalyticsScope:
    """Which sent applications to count, and how to group them in time."""

    period: Period = Period.WEEK
    applied_from: date | None = None
    applied_to: date | None = None


class GroupStats(BaseModel):
    """Reply, interview and offer counts of one group of sent applications."""

    key: str
    applied: int = Field(description="Sent applications in the group")
    responded: int = Field(description="Got any reply: screening, interview, offer or rejection")
    interviews: int = Field(description="Reached an interview or an offer")
    offers: int
    response_rate: float = Field(description="responded / applied")


class DurationStats(BaseModel):
    """Days something took, over the applications it could be measured for."""

    count: int = Field(description="How many applications the numbers are based on")
    median_days: float | None
    min_days: int | None
    max_days: int | None


class Analytics(BaseModel):
    """Where applications get answers and how fast: the whole report."""

    applied_from: date | None
    applied_to: date | None
    period: Period
    total: GroupStats
    by_status: dict[str, int] = Field(
        description="Where the counted applications are now, by current status"
    )
    wishlist: int = Field(description="Wishlist entries (not sent, so not in any other number)")
    by_source: list[GroupStats] = Field(
        description="By job board guessed from the URL; 'none' means no URL was given"
    )
    by_tag: list[GroupStats] = Field(description="Applications without tags are not listed")
    by_period: list[GroupStats] = Field(
        description="By the week (from Monday) or month the application was sent; "
        "the key is the first day of the period"
    )
    first_response_days: DurationStats = Field(
        description="Days from sending to the first reply, for replies recorded while tracking"
    )
    days_in_stage: dict[str, DurationStats] = Field(
        description="Days an application stayed in a status before moving on"
    )
    awaiting_reply: DurationStats = Field(
        description="Applications still in 'applied', by days since they were sent"
    )
    rejections_by_stage: dict[str, int] = Field(
        description="Rejections by the status they came in: applied means rejected on the CV. "
        "'unknown' for entries imported as already rejected"
    )
    interviews_held: dict[str, int] = Field(
        description="Completed interviews by kind (hr, technical, take_home, final, other)"
    )


def _durations(days: Iterable[int]) -> DurationStats:
    values = sorted(days)
    if not values:
        return DurationStats(count=0, median_days=None, min_days=None, max_days=None)
    return DurationStats(
        count=len(values),
        median_days=round(float(median(values)), 1),
        min_days=values[0],
        max_days=values[-1],
    )


def _period_key(app: Application, period: Period) -> str:
    """The first day of the week (from Monday) or month the application was sent."""
    day = app.applied_on
    if day is None:
        raise ValueError(f"application {app.id} was not sent")
    start = day.replace(day=1) if period is Period.MONTH else day - timedelta(days=day.weekday())
    return start.isoformat()


class _Calculator:
    """The counts and durations, over the history of the counted applications."""

    def __init__(
        self, apps: Sequence[Application], history: Sequence[StatusChange], tz: tzinfo | None
    ) -> None:
        self._tz = tz
        self._history: dict[int, list[StatusChange]] = defaultdict(list)
        for change in sorted(history, key=lambda h: h.changed_at):
            self._history[change.application_id].append(change)
        self._reached = {
            app.id: {h.to_status for h in self._history[app.id]} | {app.status} for app in apps
        }

    def local_date(self, moment: datetime) -> date:
        return moment.astimezone(self._tz).date()

    def group(self, key: str, members: Sequence[Application]) -> GroupStats:
        reached = [self._reached[app.id] for app in members]
        responded = sum(1 for statuses in reached if statuses & RESPONDED_STATUSES)
        return GroupStats(
            key=key,
            applied=len(members),
            responded=responded,
            interviews=sum(1 for statuses in reached if statuses & INTERVIEW_STATUSES),
            offers=sum(1 for statuses in reached if Status.OFFER in statuses),
            response_rate=round(responded / len(members), 3) if members else 0.0,
        )

    def groups(self, buckets: dict[str, list[Application]]) -> list[GroupStats]:
        stats = [self.group(key, members) for key, members in buckets.items()]
        return sorted(stats, key=lambda g: (-g.applied, g.key))

    def first_response_days(self, app: Application) -> int | None:
        """Days from sending to the first reply recorded while tracking."""
        if app.applied_on is None:
            return None
        for change in self._history[app.id]:
            if change.from_status is None:
                continue  # recorded on creation: we do not know when the reply came
            if change.to_status in RESPONDED_STATUSES:
                days = (self.local_date(change.changed_at) - app.applied_on).days
                return days if days >= 0 else None
        return None

    def stage_days(self, app: Application) -> Iterable[tuple[Status, int]]:
        """(status, days spent in it) for each status the application has left."""
        for current, following in pairwise(self._history[app.id]):
            status = current.to_status
            if status is Status.APPLIED and app.applied_on is not None:
                start = app.applied_on
            elif current.from_status is None:
                continue  # imported straight into this status: start unknown
            else:
                start = self.local_date(current.changed_at)
            days = (self.local_date(following.changed_at) - start).days
            if days >= 0:
                yield status, days

    def days_in_stage(self, apps: Iterable[Application]) -> dict[str, DurationStats]:
        by_status: dict[str, list[int]] = defaultdict(list)
        for app in apps:
            for status, days in self.stage_days(app):
                by_status[status.value].append(days)
        return {status: _durations(days) for status, days in by_status.items()}

    def rejections_by_stage(self, apps: Iterable[Application]) -> dict[str, int]:
        """Rejections by the status they came in; "unknown" if imported already rejected."""
        stages: dict[str, int] = defaultdict(int)
        for app in apps:
            for change in self._history[app.id]:
                if change.to_status is Status.REJECTED:
                    stages[change.from_status.value if change.from_status else UNKNOWN_STAGE] += 1
        return dict(sorted(stages.items()))


def _sent_between(
    apps: Iterable[Application], start: date | None, end: date | None
) -> list[Application]:
    """Sent applications, optionally only those sent within [start, end]."""
    return [
        app
        for app in apps
        if app.applied_on is not None
        and (start is None or app.applied_on >= start)
        and (end is None or app.applied_on <= end)
    ]


def _buckets(
    apps: Iterable[Application], keys: Callable[[Application], Iterable[str]]
) -> dict[str, list[Application]]:
    """Applications grouped under each key they have (an application may have several)."""
    buckets: dict[str, list[Application]] = defaultdict(list)
    for app in apps:
        for key in keys(app):
            buckets[key].append(app)
    return buckets


def _by_status(apps: Sequence[Application]) -> dict[str, int]:
    return {
        status.value: count
        for status in Status
        if (count := sum(1 for app in apps if app.status is status))
    }


def _waiting_days(apps: Iterable[Application], today: date) -> list[int]:
    """Days since sending, for applications still waiting for any reply."""
    return [
        (today - app.applied_on).days
        for app in apps
        if app.status is Status.APPLIED and app.applied_on is not None
    ]


def _interviews_held(
    apps: Iterable[Application], interviews: Iterable[Interview]
) -> dict[str, int]:
    """Completed interviews of these applications, by kind."""
    ids = {app.id for app in apps}
    held: dict[str, int] = defaultdict(int)
    for interview in interviews:
        if interview.application_id in ids and interview.outcome is InterviewOutcome.COMPLETED:
            held[interview.kind.value] += 1
    return dict(sorted(held.items()))


def build_analytics(
    apps: Sequence[Application],
    history: Sequence[StatusChange],
    interviews: Sequence[Interview],
    *,
    now: datetime,
    scope: AnalyticsScope = AnalyticsScope(),
) -> Analytics:
    """The whole report, over the applications ``scope`` selects, as of ``now``."""
    sent = _sent_between(apps, scope.applied_from, scope.applied_to)
    calc = _Calculator(sent, history, now.tzinfo)
    by_period = _buckets(sent, lambda app: [_period_key(app, scope.period)])
    first_replies = (calc.first_response_days(app) for app in sent)
    return Analytics(
        applied_from=scope.applied_from,
        applied_to=scope.applied_to,
        period=scope.period,
        total=calc.group("total", sent),
        by_status=_by_status(sent),
        wishlist=sum(1 for app in apps if app.status is Status.WISHLIST),
        by_source=calc.groups(_buckets(sent, lambda app: [app.source or NO_SOURCE])),
        by_tag=calc.groups(_buckets(sent, lambda app: app.tags)),
        by_period=[calc.group(key, by_period[key]) for key in sorted(by_period)],
        first_response_days=_durations(days for days in first_replies if days is not None),
        days_in_stage=calc.days_in_stage(sent),
        awaiting_reply=_durations(_waiting_days(sent, now.date())),
        rejections_by_stage=calc.rejections_by_stage(sent),
        interviews_held=_interviews_held(sent, interviews),
    )
