"""The interview rules as pure functions: the stage a meeting proves, the follow-up after it,
and which meetings still need their outcome."""

from datetime import date, timedelta

import pytest

from job_tracker.domain import interviews
from job_tracker.domain.errors import InvalidInputError, NotAllowedError
from job_tracker.domain.limits import MAX_INTERVIEW_MINUTES
from job_tracker.domain.models import Application, Interview, InterviewKind, InterviewOutcome
from job_tracker.domain.statuses import Status

from ..builders import application, at, interview


@pytest.mark.parametrize(
    ("current", "kind", "expected"),
    [
        (Status.APPLIED, InterviewKind.HR, Status.SCREENING),
        (Status.APPLIED, InterviewKind.TECHNICAL, Status.INTERVIEW),
        (Status.SCREENING, InterviewKind.FINAL, Status.INTERVIEW),
        (Status.GHOSTED, InterviewKind.HR, Status.SCREENING),  # a late reply
        (Status.WISHLIST, InterviewKind.TAKE_HOME, Status.INTERVIEW),
        (Status.INTERVIEW, InterviewKind.HR, None),  # never backwards
        (Status.INTERVIEW, InterviewKind.TECHNICAL, None),  # already there
        (Status.OFFER, InterviewKind.FINAL, None),
        (Status.APPLIED, InterviewKind.OTHER, None),  # proves nothing
        (Status.REJECTED, InterviewKind.HR, None),
    ],
)
def test_status_after_scheduling(
    current: Status, kind: InterviewKind, expected: Status | None
) -> None:
    assert interviews.status_after_scheduling(current, kind) == expected


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        (application(), date(2026, 12, 29)),  # days after the meeting
        (application(follow_up_on=date(2026, 12, 20), auto=True), date(2026, 12, 29)),  # later
        (application(follow_up_on=date(2026, 12, 20)), None),  # set by hand: kept
        (application(follow_up_on=date(2027, 1, 5), auto=True), None),  # already later
    ],
)
def test_follow_up_after_interview(app: Application, expected: date | None) -> None:
    assert interviews.follow_up_after_interview(app, interview(at(22)), days=7) == expected


@pytest.mark.parametrize(
    ("meeting", "days"),
    [
        (interview(at(22)), None),  # automatic follow-ups are off
        (interview(at(22), outcome=InterviewOutcome.CANCELLED), 7),
    ],
)
def test_no_follow_up_without_a_meeting_or_the_setting(
    meeting: Interview, days: int | None
) -> None:
    assert interviews.follow_up_after_interview(application(), meeting, days=days) is None


def test_a_meeting_ends_after_its_length_or_an_hour() -> None:
    starts = at(18, 10)
    assert not interviews.has_ended(interview(starts), starts + timedelta(minutes=59))
    assert interviews.has_ended(interview(starts), starts + timedelta(hours=1))
    assert not interviews.has_ended(interview(starts, minutes=90), starts + timedelta(hours=1))


def test_only_finished_scheduled_meetings_need_an_outcome() -> None:
    now = at(18, 12)
    over = interview(at(18, 9))
    under_way = interview(at(18, 11, 30))
    recorded = interview(at(17), outcome=InterviewOutcome.COMPLETED)
    assert interviews.needing_outcome([over, under_way, recorded], now) == [over]


def test_a_meeting_lasts_between_a_minute_and_a_day() -> None:
    interviews.check_duration(None)
    interviews.check_duration(45)
    for minutes in (0, MAX_INTERVIEW_MINUTES + 1):
        with pytest.raises(InvalidInputError, match="duration_minutes"):
            interviews.check_duration(minutes)


def test_a_finished_application_gets_no_new_meetings() -> None:
    interviews.check_can_schedule(application(Status.GHOSTED))  # a late reply may come
    with pytest.raises(NotAllowedError, match="gets no new interviews"):
        interviews.check_can_schedule(application(Status.REJECTED))


def test_a_meeting_is_completed_only_once_it_has_started() -> None:
    interviews.check_can_complete(at(18, 10), at(18, 10))
    with pytest.raises(InvalidInputError, match="has not started yet"):
        interviews.check_can_complete(at(18, 11), at(18, 10))
