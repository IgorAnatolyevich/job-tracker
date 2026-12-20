"""When the reply date of an application imported already answered may be filled in."""

from datetime import date, datetime, timedelta

import pytest

from job_tracker.domain.errors import InvalidInputError, NotAllowedError
from job_tracker.domain.imports import check_reply_date
from job_tracker.domain.statuses import Status

from ..builders import NOW, application, at, change

APP = application(Status.REJECTED, applied_on=date(2026, 12, 10))
IMPORTED = [change(1, at(15), None, Status.REJECTED)]


def test_an_imported_reply_may_get_its_date() -> None:
    assert check_reply_date(APP, IMPORTED, at(12), NOW) == date(2026, 12, 10)


def test_a_reply_recorded_while_tracking_already_has_its_date() -> None:
    tracked = [
        change(1, at(10), None, Status.APPLIED),
        change(1, at(12), Status.APPLIED, Status.REJECTED),
    ]
    with pytest.raises(NotAllowedError, match="did not start out answered"):
        check_reply_date(APP, tracked, at(12), NOW)


@pytest.mark.parametrize(
    ("replied_at", "reason"),
    [
        (NOW + timedelta(hours=1), "in the future"),
        (at(9), "before the application date"),
    ],
)
def test_the_reply_date_must_fit_the_application(replied_at: datetime, reason: str) -> None:
    with pytest.raises(InvalidInputError, match=reason):
        check_reply_date(APP, IMPORTED, replied_at, NOW)


def test_the_reply_came_before_the_next_recorded_change() -> None:
    history = [*IMPORTED, change(1, at(13), Status.SCREENING, Status.INTERVIEW)]
    with pytest.raises(InvalidInputError, match="after the next recorded status change"):
        check_reply_date(APP, history, at(14), NOW)
