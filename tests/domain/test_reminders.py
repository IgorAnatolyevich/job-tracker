"""The reminder rules as pure functions: follow-up planning, silence, attention."""

from datetime import date, datetime

import pytest

from job_tracker.domain import reminders
from job_tracker.domain.models import Application, StatusChange
from job_tracker.domain.statuses import Status

from ..builders import UTC_PLUS_2, application

TODAY = date(2026, 12, 18)


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        (application(Status.SCREENING), (date(2026, 12, 25), True)),
        (application(Status.SCREENING, date(2026, 12, 19), auto=True), (date(2026, 12, 25), True)),
        (application(Status.SCREENING, date(2026, 12, 19)), (date(2026, 12, 19), False)),
        (application(Status.GHOSTED, date(2026, 12, 19)), (None, False)),
        (application(Status.REJECTED, date(2026, 12, 19), auto=True), (None, False)),
        (application(Status.WISHLIST, date(2026, 12, 19), auto=True), (None, False)),
        (application(Status.WISHLIST, date(2026, 12, 19)), (date(2026, 12, 19), False)),
    ],
)
def test_follow_up_after_change(app: Application, expected: tuple[date | None, bool]) -> None:
    assert reminders.follow_up_after_change(app, today=TODAY, days=7) == expected


def test_follow_up_after_change_when_turned_off() -> None:
    assert reminders.follow_up_after_change(
        application(Status.APPLIED), today=TODAY, days=None
    ) == (
        None,
        False,
    )


def test_quiet_applications_use_the_latest_real_change() -> None:
    app = application(Status.SCREENING)
    history = [
        StatusChange(
            application_id=1,
            changed_at=datetime(2026, 12, 15, 9, 0, tzinfo=UTC_PLUS_2),
            from_status=None,
            to_status=Status.APPLIED,
        ),
        StatusChange(
            application_id=1,
            changed_at=datetime(2026, 12, 8, 9, 0, tzinfo=UTC_PLUS_2),
            from_status=Status.APPLIED,
            to_status=Status.SCREENING,
        ),
    ]
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2)
    [quiet] = reminders.quiet_applications([app], history, now=now)
    assert (quiet.last_activity, quiet.quiet_days) == (date(2026, 12, 8), 10)
    assert reminders.quiet_applications([app], history, now=now, min_days=11) == []


@pytest.mark.parametrize(
    ("status", "quiet_days", "booked", "expected"),
    [
        (Status.APPLIED, 3, False, reminders.Attention.NONE),
        (Status.APPLIED, 7, False, reminders.Attention.QUIET),
        (Status.SCREENING, 13, False, reminders.Attention.QUIET),
        (Status.OFFER, 14, False, reminders.Attention.STALE),
        (Status.INTERVIEW, 30, True, reminders.Attention.NONE),  # a booked meeting is not silence
        (Status.WISHLIST, 60, False, reminders.Attention.NONE),  # nobody to wait for
        (Status.GHOSTED, 60, False, reminders.Attention.NONE),
        (Status.REJECTED, 60, False, reminders.Attention.NONE),
    ],
)
def test_attention(
    status: Status, quiet_days: int, booked: bool, expected: reminders.Attention
) -> None:
    level = reminders.attention(
        status, quiet_days, interview_booked=booked, quiet_after=7, stale_after=14
    )
    assert level is expected


def test_attention_when_follow_ups_come_later_than_ghosting() -> None:
    level = reminders.attention(
        Status.APPLIED, 15, interview_booked=False, quiet_after=20, stale_after=14
    )
    assert level is reminders.Attention.STALE
