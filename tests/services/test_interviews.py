"""Interviews as events: scheduling, rescheduling, outcomes, the week ahead, analytics.

The clock starts on Friday 18 December 2026, 12:00 at UTC+2 (see conftest)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from job_tracker.domain.errors import InvalidInputError, NotAllowedError, NotFoundError
from job_tracker.domain.models import InterviewKind, InterviewOutcome, NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker

from ..builders import FakeClock, applied, at, schedule_interview, update_interview


def test_scheduling_stores_the_meeting_and_shows_it_with_the_application(
    tracker: Tracker,
) -> None:
    app = applied(tracker)
    interview = schedule_interview(
        tracker,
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
    interview = schedule_interview(
        tracker, app.id, datetime(2026, 12, 22, 15, 0), InterviewKind.HR
    ).interview
    assert interview.scheduled_at == at(22)


def test_times_come_back_in_local_time_whatever_zone_they_came_in(
    tracker: Tracker,
) -> None:
    app = applied(tracker)
    utc = datetime(2026, 12, 22, 13, 0, tzinfo=UTC)
    interview = schedule_interview(tracker, app.id, utc, InterviewKind.HR).interview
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
    updated = schedule_interview(tracker, app.id, at(22), kind).application
    assert updated.status is expected


@pytest.mark.parametrize("final", [Status.REJECTED, Status.WITHDRAWN])
def test_a_finished_application_gets_no_interviews(tracker: Tracker, final: Status) -> None:
    app = applied(tracker)
    tracker.applications.change_status(app.id, final)
    with pytest.raises(NotAllowedError, match="finished"):
        schedule_interview(tracker, app.id, at(22), InterviewKind.HR)


def test_scheduling_for_an_unknown_application_fails(tracker: Tracker) -> None:
    with pytest.raises(NotFoundError):
        schedule_interview(tracker, 99, at(22), InterviewKind.HR)


def test_the_follow_up_moves_to_a_week_after_the_meeting(tracker: Tracker) -> None:
    app = applied(tracker)  # automatic follow-up: 17 Dec
    updated = schedule_interview(tracker, app.id, at(30), InterviewKind.TECHNICAL).application
    assert (updated.follow_up_on, updated.follow_up_auto) == (date(2027, 1, 6), True)


def test_a_follow_up_set_by_hand_stays(tracker: Tracker) -> None:
    app = applied(tracker)
    tracker.applications.set_follow_up(app.id, date(2026, 12, 21))
    updated = schedule_interview(tracker, app.id, at(30), InterviewKind.TECHNICAL).application
    assert (updated.follow_up_on, updated.follow_up_auto) == (date(2026, 12, 21), False)


def test_rescheduling_changes_only_what_is_given(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = schedule_interview(
        tracker, app.id, at(22), InterviewKind.HR, with_whom="Anna", notes="bring questions"
    ).interview
    moved = update_interview(tracker, interview.id, scheduled_at=at(23, 10))
    assert moved.scheduled_at == at(23, 10)
    assert (moved.with_whom, moved.notes, moved.kind) == (
        "Anna",
        "bring questions",
        InterviewKind.HR,
    )


def test_recording_how_it_went(tracker: Tracker, clock: FakeClock) -> None:
    app = applied(tracker)
    interview = schedule_interview(tracker, app.id, at(18, 10), InterviewKind.HR).interview
    done = update_interview(
        tracker, interview.id, outcome=InterviewOutcome.COMPLETED, notes="Salary range discussed"
    )
    assert (done.outcome, done.notes) == (InterviewOutcome.COMPLETED, "Salary range discussed")


def test_a_future_interview_cannot_be_completed(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = schedule_interview(tracker, app.id, at(22), InterviewKind.HR).interview
    with pytest.raises(InvalidInputError, match="not started"):
        update_interview(tracker, interview.id, outcome=InterviewOutcome.COMPLETED)
    # Moving it into the past in the same call is fine: it happened earlier than recorded.
    done = update_interview(
        tracker, interview.id, scheduled_at=at(17), outcome=InterviewOutcome.COMPLETED
    )
    assert done.outcome is InterviewOutcome.COMPLETED


def test_an_unknown_interview_is_not_found(tracker: Tracker) -> None:
    with pytest.raises(NotFoundError):
        update_interview(tracker, 999, outcome=InterviewOutcome.CANCELLED)


def test_a_blank_text_clears_the_field(tracker: Tracker) -> None:
    app = applied(tracker)
    interview = schedule_interview(
        tracker, app.id, at(22), InterviewKind.HR, location="Zoom"
    ).interview
    assert update_interview(tracker, interview.id, location="  ").location is None


def test_upcoming_interviews_cover_today_through_n_days(
    tracker: Tracker,
) -> None:
    first = applied(tracker, "First")
    second = applied(tracker, "Second")
    earlier_today = schedule_interview(tracker, first.id, at(18, 9), InterviewKind.HR).interview
    schedule_interview(tracker, second.id, at(25, 23), InterviewKind.FINAL)
    schedule_interview(tracker, second.id, at(26, 0), InterviewKind.OTHER)  # day 8
    cancelled = schedule_interview(tracker, first.id, at(20), InterviewKind.TECHNICAL).interview
    update_interview(tracker, cancelled.id, outcome=InterviewOutcome.CANCELLED)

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
    schedule_interview(tracker, app.id, at(19, 11), InterviewKind.TECHNICAL)  # tomorrow
    schedule_interview(tracker, app.id, at(21, 11), InterviewKind.FINAL)  # Monday: not soon
    past = schedule_interview(
        tracker, app.id, at(17, 11), InterviewKind.HR, duration_minutes=30
    ).interview
    running = schedule_interview(tracker, app.id, at(18, 11, 30), InterviewKind.OTHER).interview

    summary = tracker.reminders.daily_summary()
    assert [i.interview.scheduled_at for i in summary.interviews_soon] == [
        at(18, 11, 30),
        at(19, 11),
    ]
    assert [i.interview.id for i in summary.interviews_to_record] == [past.id]

    update_interview(tracker, past.id, outcome=InterviewOutcome.COMPLETED)
    clock.advance(days=0, hours=1)  # the 11:30 meeting is over now
    assert [i.interview.id for i in tracker.reminders.daily_summary().interviews_to_record] == [
        running.id
    ]


def test_analytics_count_held_interviews_and_where_rejections_come(
    tracker: Tracker,
) -> None:
    cv = applied(tracker, "CV")
    tracker.applications.change_status(cv.id, Status.REJECTED)
    after_call = applied(tracker, "Call")
    hr = schedule_interview(tracker, after_call.id, at(15), InterviewKind.HR).interview
    update_interview(tracker, hr.id, outcome=InterviewOutcome.COMPLETED)
    tech = schedule_interview(tracker, after_call.id, at(17), InterviewKind.TECHNICAL).interview
    update_interview(tracker, tech.id, outcome=InterviewOutcome.COMPLETED)
    tracker.applications.change_status(after_call.id, Status.REJECTED)
    schedule_interview(tracker, applied(tracker, "Later").id, at(22), InterviewKind.HR)

    stats = tracker.reports.analytics()
    assert stats.rejections_by_stage == {"applied": 1, "interview": 1}
    assert stats.interviews_held == {"hr": 1, "technical": 1}
