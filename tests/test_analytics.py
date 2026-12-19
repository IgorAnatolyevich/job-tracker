from datetime import date, datetime

import pytest

from job_tracker.domain.analytics import Period
from job_tracker.domain.errors import InvalidInputError
from job_tracker.domain.models import NewApplication
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker

from .conftest import UTC_PLUS_2, FakeClock


def on(clock: FakeClock, day: int, month: int = 12) -> None:
    clock.now = datetime(2026, month, day, 12, 0, tzinfo=UTC_PLUS_2)


@pytest.fixture
def history(tracker: Tracker, clock: FakeClock) -> dict[str, int]:
    """A month of job hunting, written the way it would happen day by day.

    A  linkedin, tag remote: applied 1 Dec, screening 5th, interview 10th, rejected 15th
    B  greenhouse:           applied 1 Dec, rejected 3rd
    C  linkedin, tag remote: applied 8 Dec, still waiting
    D  no URL:               applied 9 Dec, ghosted 15th
    F  no URL:               imported on 10 Dec as already rejected, applied 20 Nov
    E  wishlist:             never sent, never counted
    """

    def add(company: str, **fields: object) -> int:
        return tracker.applications.add(NewApplication(company=company, role="Dev", **fields)).id

    on(clock, 1)
    ids = {
        "A": add(
            "A",
            applied_on=date(2026, 12, 1),
            url="https://linkedin.com/jobs/view/1",
            tags=["remote"],
        ),
        "B": add(
            "B", applied_on=date(2026, 12, 1), url="https://job-boards.greenhouse.io/b/jobs/2"
        ),
    }
    on(clock, 3)
    tracker.applications.change_status(ids["B"], Status.REJECTED)
    on(clock, 5)
    tracker.applications.change_status(ids["A"], Status.SCREENING)
    on(clock, 8)
    ids["C"] = add(
        "C", applied_on=date(2026, 12, 8), url="https://linkedin.com/jobs/view/3", tags=["remote"]
    )
    on(clock, 9)
    ids["D"] = add("D", applied_on=date(2026, 12, 9))
    on(clock, 10)
    tracker.applications.change_status(ids["A"], Status.INTERVIEW)
    ids["F"] = add("F", applied_on=date(2026, 11, 20), status=Status.REJECTED)
    on(clock, 15)
    tracker.applications.change_status(ids["A"], Status.REJECTED)
    tracker.applications.change_status(ids["D"], Status.GHOSTED)
    ids["E"] = add("E")
    on(clock, 18)
    return ids


@pytest.mark.usefixtures("history")
class TestAMonthOfApplications:
    def test_totals_count_only_sent_applications(self, tracker: Tracker) -> None:
        total = tracker.reports.analytics().total
        assert (total.applied, total.responded, total.interviews, total.offers) == (5, 3, 1, 0)
        assert total.response_rate == 0.6

    def test_by_source_biggest_group_first(self, tracker: Tracker) -> None:
        rows = [(g.key, g.applied, g.responded) for g in tracker.reports.analytics().by_source]
        assert rows == [("linkedin", 2, 1), ("none", 2, 1), ("greenhouse", 1, 1)]

    def test_by_tag(self, tracker: Tracker) -> None:
        rows = [(g.key, g.applied, g.responded) for g in tracker.reports.analytics().by_tag]
        assert rows == [("remote", 2, 1)]

    def test_by_week_starts_on_monday_in_date_order(self, tracker: Tracker) -> None:
        rows = [(g.key, g.applied, g.responded) for g in tracker.reports.analytics().by_period]
        assert rows == [("2026-11-16", 1, 1), ("2026-11-30", 2, 2), ("2026-12-07", 2, 0)]

    def test_by_month(self, tracker: Tracker) -> None:
        stats = tracker.reports.analytics(period=Period.MONTH)
        assert [(g.key, g.applied) for g in stats.by_period] == [
            ("2026-11-01", 1),
            ("2026-12-01", 4),
        ]

    def test_first_reply_ignores_entries_imported_with_a_reply(self, tracker: Tracker) -> None:
        first = tracker.reports.analytics().first_response_days
        assert (first.count, first.median_days, first.min_days, first.max_days) == (2, 3.0, 2, 4)

    def test_days_in_each_stage(self, tracker: Tracker) -> None:
        stages = tracker.reports.analytics().days_in_stage
        assert set(stages) == {"applied", "screening", "interview"}
        applied = stages["applied"]  # A: 4, B: 2, D: 6 (until ghosted)
        assert (applied.count, applied.median_days, applied.max_days) == (3, 4.0, 6)
        assert stages["screening"].median_days == 5.0
        assert stages["interview"].median_days == 5.0

    def test_applications_still_waiting(self, tracker: Tracker) -> None:
        waiting = tracker.reports.analytics().awaiting_reply
        assert (waiting.count, waiting.max_days) == (1, 10)

    def test_date_range_limits_everything(self, tracker: Tracker) -> None:
        stats = tracker.reports.analytics(applied_from=date(2026, 12, 7))
        assert (stats.total.applied, stats.total.responded) == (2, 0)
        assert stats.first_response_days.count == 0
        assert [g.key for g in stats.by_source] == ["linkedin", "none"]


def test_empty_tracker(tracker: Tracker) -> None:
    stats = tracker.reports.analytics()
    assert stats.total.applied == 0
    assert stats.total.response_rate == 0.0
    assert stats.by_source == stats.by_tag == stats.by_period == []
    assert stats.first_response_days.median_days is None
    assert stats.days_in_stage == {}


def test_period_given_as_plain_text(tracker: Tracker) -> None:
    tracker.applications.add(NewApplication(company="A", role="Dev", applied_on=date(2026, 12, 9)))
    stats = tracker.reports.analytics(period="month")  # type: ignore[arg-type]
    assert [g.key for g in stats.by_period] == ["2026-12-01"]
    assert stats.period is Period.MONTH
    with pytest.raises(InvalidInputError, match="period"):
        tracker.reports.analytics(period="year")  # type: ignore[arg-type]


def test_reversed_date_range_is_refused(tracker: Tracker) -> None:
    with pytest.raises(InvalidInputError, match="applied_from"):
        tracker.reports.analytics(applied_from=date(2026, 12, 10), applied_to=date(2026, 12, 1))


def test_reply_dates_use_the_local_calendar_day(tracker: Tracker, clock: FakeClock) -> None:
    """A reply at 01:00 local time is 23:00 UTC the day before; the local day counts."""
    clock.now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC_PLUS_2)
    app = tracker.applications.add(
        NewApplication(company="A", role="Dev", applied_on=date(2026, 12, 1))
    )
    clock.now = datetime(2026, 12, 3, 1, 0, tzinfo=UTC_PLUS_2)
    tracker.applications.change_status(app.id, Status.SCREENING)
    assert tracker.reports.analytics().first_response_days.max_days == 2
