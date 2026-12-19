"""Interviews as events: scheduling, rescheduling, outcomes, the week ahead, analytics.

The clock starts on Friday 18 December 2026, 12:00 at UTC+2 (see conftest).
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from job_tracker.domain.errors import InvalidInputError, NotAllowedError, NotFoundError
from job_tracker.domain.models import InterviewKind, InterviewOutcome, NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker

from .conftest import UTC_PLUS_2, FakeClock


def applied(tracker: Tracker, company: str = "Acme", **extra: object):
    return tracker.applications.add(
        NewApplication(company=company, role="Dev", applied_on=date(2026, 12, 10), **extra)
    )


def at(day: int, hour: int = 15, minute: int = 0) -> datetime:
    """A moment in December 2026, local time."""
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC_PLUS_2)


# -- scheduling ---------------------------------------------------------------------------


def test_scheduling_stores_the_meeting_and_shows_it_with_the_application(
    tracker: Tracker,
) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(
        app.id,
        at(22),
        InterviewKind.TECHNICAL,
        duration_minutes=90,
        with_whom="  Anna (team lead)  ",
        location="https://meet.example/abc",
    ).interview
    assert interview.scheduled_at == at(22)
    assert (interview.kind, interview.outcome) == (
        InterviewKind.TECHNICAL,
        InterviewOutcome.SCHEDULED,
    )
    assert interview.with_whom == "Anna (team lead)"
    assert tracker.applications.details(app.id).interviews == [interview]


def test_a_time_without_timezone_is_local_time(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(
        app.id, datetime(2026, 12, 22, 15, 0), InterviewKind.HR
    ).interview
    assert interview.scheduled_at == at(22)


def test_times_come_back_in_local_time_whatever_zone_they_came_in(
    tracker: Tracker,
) -> None:
    app = applied(tracker)
    utc = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    interview = tracker.interviews.schedule(app.id, utc, InterviewKind.HR).interview
    assert interview.scheduled_at.utcoffset() == timedelta(hours=2)
    assert interview.scheduled_at == at(22)


@pytest.mark.parametrize(
    ("start", "kind", "expected"),
    [
        (Status.APPLIED, InterviewKind.HR, Status.SCREENING),
        (Status.APPLIED, InterviewKind.TECHNICAL, Status.INTERVIEW),
        (Status.SCREENING, InterviewKind.FINAL, Status.INTERVIEW),
        (Status.GHOSTED, InterviewKind.HR, Status.SCREENING),  # a late reply
        (Status.WISHLIST, InterviewKind.HR, Status.SCREENING),  # a recruiter reached out
        (Status.INTERVIEW, InterviewKind.HR, Status.INTERVIEW),  # never backwards
        (Status.OFFER, InterviewKind.FINAL, Status.OFFER),
        (Status.APPLIED, InterviewKind.OTHER, Status.APPLIED),
    ],
)
def test_scheduling_moves_the_application_forward(
    tracker: Tracker, start: Status, kind: InterviewKind, expected: Status
) -> None:
    if start is Status.WISHLIST:
        app = tracker.applications.add(NewApplication(company="Acme", role="Dev"))
    else:
        app = applied(tracker)
        if start is not Status.APPLIED:
            tracker.applications.change_status(app.id, start)
    updated = tracker.interviews.schedule(app.id, at(22), kind).application
    assert updated.status is expected


@pytest.mark.parametrize("final", [Status.REJECTED, Status.WITHDRAWN])
def test_a_finished_application_gets_no_interviews(tracker: Tracker, final: Status) -> None:
    app = applied(tracker)
    tracker.applications.change_status(app.id, final)
    with pytest.raises(NotAllowedError, match="finished"):
        tracker.interviews.schedule(app.id, at(22), InterviewKind.HR)


def test_scheduling_for_an_unknown_application_fails(tracker: Tracker) -> None:
    with pytest.raises(NotFoundError):
        tracker.interviews.schedule(99, at(22), InterviewKind.HR)


@pytest.mark.parametrize("minutes", [0, -5, 24 * 60 + 1])
def test_duration_must_be_sensible(tracker: Tracker, minutes: int) -> None:
    app = applied(tracker)
    with pytest.raises(InvalidInputError, match="duration_minutes"):
        tracker.interviews.schedule(app.id, at(22), InterviewKind.HR, duration_minutes=minutes)


# -- follow-ups ---------------------------------------------------------------------------


def test_the_follow_up_moves_to_a_week_after_the_meeting(tracker: Tracker) -> None:
    app = applied(tracker)  # automatic follow-up: 17 Dec
    updated = tracker.interviews.schedule(app.id, at(30), InterviewKind.TECHNICAL).application
    assert (updated.follow_up_on, updated.follow_up_auto) == (date(2027, 1, 6), True)


def test_a_follow_up_set_by_hand_stays(tracker: Tracker) -> None:
    app = applied(tracker)
    tracker.applications.set_follow_up(app.id, date(2026, 12, 21))
    updated = tracker.interviews.schedule(app.id, at(30), InterviewKind.TECHNICAL).application
    assert (updated.follow_up_on, updated.follow_up_auto) == (date(2026, 12, 21), False)


# -- updating -----------------------------------------------------------------------------


def test_rescheduling_changes_only_what_is_given(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(
        app.id, at(22), InterviewKind.HR, with_whom="Anna", notes="bring questions"
    ).interview
    moved = tracker.interviews.update(interview.id, scheduled_at=at(23, 10))
    assert moved.scheduled_at == at(23, 10)
    assert (moved.with_whom, moved.notes, moved.kind) == (
        "Anna",
        "bring questions",
        InterviewKind.HR,
    )


def test_recording_how_it_went(tracker: Tracker, clock: FakeClock) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(app.id, at(18, 10), InterviewKind.HR).interview
    done = tracker.interviews.update(
        interview.id, outcome=InterviewOutcome.COMPLETED, notes="Salary range discussed"
    )
    assert (done.outcome, done.notes) == (InterviewOutcome.COMPLETED, "Salary range discussed")


def test_a_future_interview_cannot_be_completed(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(app.id, at(22), InterviewKind.HR).interview
    with pytest.raises(InvalidInputError, match="not started"):
        tracker.interviews.update(interview.id, outcome=InterviewOutcome.COMPLETED)
    # Moving it into the past in the same call is fine: it happened earlier than recorded.
    done = tracker.interviews.update(
        interview.id, scheduled_at=at(17), outcome=InterviewOutcome.COMPLETED
    )
    assert done.outcome is InterviewOutcome.COMPLETED


def test_an_update_needs_something_to_change(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(app.id, at(22), InterviewKind.HR).interview
    with pytest.raises(InvalidInputError, match="nothing to change"):
        tracker.interviews.update(interview.id)
    with pytest.raises(NotFoundError):
        tracker.interviews.update(999, outcome=InterviewOutcome.CANCELLED)


def test_a_blank_text_clears_the_field(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = tracker.interviews.schedule(
        app.id, at(22), InterviewKind.HR, location="Zoom"
    ).interview
    assert tracker.interviews.update(interview.id, location="  ").location is None


# -- the week ahead and the daily summary ------------------------------------------------


def test_upcoming_interviews_cover_today_through_n_days(
    tracker: Tracker,
) -> None:
    first = applied(tracker, "First")
    second = applied(tracker, "Second")
    earlier_today = tracker.interviews.schedule(first.id, at(18, 9), InterviewKind.HR).interview
    tracker.interviews.schedule(second.id, at(25, 23), InterviewKind.FINAL)
    tracker.interviews.schedule(second.id, at(26, 0), InterviewKind.OTHER)  # day 8
    cancelled = tracker.interviews.schedule(first.id, at(20), InterviewKind.TECHNICAL).interview
    tracker.interviews.update(cancelled.id, outcome=InterviewOutcome.CANCELLED)

    week = tracker.interviews.upcoming(days=7)
    assert [(i.company, i.interview.scheduled_at) for i in week] == [
        ("First", earlier_today.scheduled_at),
        ("Second", at(25, 23)),
    ]
    assert [i.company for i in tracker.interviews.upcoming(days=0)] == ["First"]
    # An invitation to a technical round counts even if that round was later cancelled.
    assert week[0].status is Status.INTERVIEW


def test_upcoming_interviews_refuse_a_bad_range(tracker: Tracker) -> None:
    with pytest.raises(InvalidInputError, match="days"):
        tracker.interviews.upcoming(days=-1)


def test_daily_summary_shows_meetings_soon_and_ones_to_record(
    tracker: Tracker, clock: FakeClock
) -> None:
    app = applied(tracker)
    tracker.interviews.schedule(app.id, at(19, 11), InterviewKind.TECHNICAL)  # tomorrow
    tracker.interviews.schedule(app.id, at(21, 11), InterviewKind.FINAL)  # Monday: not soon
    past = tracker.interviews.schedule(
        app.id, at(17, 11), InterviewKind.HR, duration_minutes=30
    ).interview
    running = tracker.interviews.schedule(app.id, at(18, 11, 30), InterviewKind.OTHER).interview

    summary = tracker.reminders.daily_summary()
    assert [i.interview.scheduled_at for i in summary.interviews_soon] == [
        at(18, 11, 30),
        at(19, 11),
    ]
    assert [i.interview.id for i in summary.interviews_to_record] == [past.id]

    tracker.interviews.update(past.id, outcome=InterviewOutcome.COMPLETED)
    clock.advance(days=0, hours=1)  # the 11:30 meeting is over now
    assert [i.interview.id for i in tracker.reminders.daily_summary().interviews_to_record] == [
        running.id
    ]


# -- analytics ----------------------------------------------------------------------------


def test_analytics_count_held_interviews_and_where_rejections_come(
    tracker: Tracker,
) -> None:
    cv = applied(tracker, "CV")
    tracker.applications.change_status(cv.id, Status.REJECTED)
    after_call = applied(tracker, "Call")
    hr = tracker.interviews.schedule(after_call.id, at(15), InterviewKind.HR).interview
    tracker.interviews.update(hr.id, outcome=InterviewOutcome.COMPLETED)
    tech = tracker.interviews.schedule(after_call.id, at(17), InterviewKind.TECHNICAL).interview
    tracker.interviews.update(tech.id, outcome=InterviewOutcome.COMPLETED)
    tracker.applications.change_status(after_call.id, Status.REJECTED)
    tracker.interviews.schedule(applied(tracker, "Later").id, at(22), InterviewKind.HR)

    stats = tracker.reports.analytics()
    assert stats.rejections_by_stage == {"applied": 1, "interview": 1}
    assert stats.interviews_held == {"hr": 1, "technical": 1}
