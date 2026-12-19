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
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum
from itertools import pairwise
from statistics import median

from pydantic import BaseModel, Field

from .models import Application, Interview, InterviewOutcome, StatusChange
from .statuses import INTERVIEW_STATUSES, RESPONDED_STATUSES, Status

NO_SOURCE = "none"


class Period(StrEnum):
    WEEK = "week"
    MONTH = "month"


class GroupStats(BaseModel):
    key: str
    applied: int = Field(description="Sent applications in the group")
    responded: int = Field(description="Got any reply: screening, interview, offer or rejection")
    interviews: int = Field(description="Reached an interview or an offer")
    offers: int
    response_rate: float = Field(description="responded / applied")


class DurationStats(BaseModel):
    count: int = Field(description="How many applications the numbers are based on")
    median_days: float | None
    min_days: int | None
    max_days: int | None


class Analytics(BaseModel):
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


def _period_start(day: date, period: Period) -> date:
    if period == Period.MONTH:
        return day.replace(day=1)
    return day - timedelta(days=day.weekday())


class _Calculator:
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

    def history(self, app_id: int) -> list[StatusChange]:
        return self._history[app_id]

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

    def first_response_days(self, app_id: int, applied_on: date) -> int | None:
        for change in self._history[app_id]:
            if change.from_status is None:
                continue  # recorded on creation: we do not know when the reply came
            if change.to_status in RESPONDED_STATUSES:
                days = (self.local_date(change.changed_at) - applied_on).days
                return days if days >= 0 else None
        return None

    def stage_days(self, app_id: int, applied_on: date) -> Iterable[tuple[Status, int]]:
        changes = self._history[app_id]
        for current, following in pairwise(changes):
            status = current.to_status
            if status is Status.APPLIED:
                start = applied_on
            elif current.from_status is None:
                continue  # imported straight into this status: start unknown
            else:
                start = self.local_date(current.changed_at)
            days = (self.local_date(following.changed_at) - start).days
            if days >= 0:
                yield status, days


def build_analytics(
    apps: Sequence[Application],
    history: Sequence[StatusChange],
    *,
    today: date,
    tz: tzinfo | None,
    period: Period = Period.WEEK,
    applied_from: date | None = None,
    applied_to: date | None = None,
    interviews: Sequence[Interview] = (),
) -> Analytics:
    sent = [
        app
        for app in apps
        if app.applied_on is not None
        and (applied_from is None or app.applied_on >= applied_from)
        and (applied_to is None or app.applied_on <= applied_to)
    ]
    calc = _Calculator(sent, history, tz)

    by_source: dict[str, list[Application]] = defaultdict(list)
    by_tag: dict[str, list[Application]] = defaultdict(list)
    by_period: dict[str, list[Application]] = defaultdict(list)
    stage_days: dict[str, list[int]] = defaultdict(list)
    first_response: list[int] = []
    waiting: list[int] = []
    rejections: dict[str, int] = defaultdict(int)

    for app in sent:
        applied_on = app.applied_on
        if applied_on is None:  # never true after the filter above; narrows the type
            continue
        by_source[app.source or NO_SOURCE].append(app)
        for tag in app.tags:
            by_tag[tag].append(app)
        by_period[_period_start(applied_on, period).isoformat()].append(app)

        days = calc.first_response_days(app.id, applied_on)
        if days is not None:
            first_response.append(days)
        for status, spent in calc.stage_days(app.id, applied_on):
            stage_days[status.value].append(spent)
        if app.status is Status.APPLIED:
            waiting.append((today - applied_on).days)
        for change in calc.history(app.id):
            if change.to_status is Status.REJECTED:
                stage = change.from_status.value if change.from_status else "unknown"
                rejections[stage] += 1

    sent_ids = {app.id for app in sent}
    held: dict[str, int] = defaultdict(int)
    for interview in interviews:
        if interview.application_id in sent_ids and interview.outcome is InterviewOutcome.COMPLETED:
            held[interview.kind.value] += 1

    return Analytics(
        applied_from=applied_from,
        applied_to=applied_to,
        period=period,
        total=calc.group("total", sent),
        by_status={
            status.value: count
            for status in Status
            if (count := sum(1 for app in sent if app.status is status))
        },
        wishlist=sum(1 for app in apps if app.status is Status.WISHLIST),
        by_source=calc.groups(by_source),
        by_tag=calc.groups(by_tag),
        by_period=[calc.group(key, by_period[key]) for key in sorted(by_period)],
        first_response_days=_durations(first_response),
        days_in_stage={status: _durations(days) for status, days in stage_days.items()},
        awaiting_reply=_durations(waiting),
        rejections_by_stage=dict(sorted(rejections.items())),
        interviews_held=dict(sorted(held.items())),
    )
