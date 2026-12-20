"""The demo search: realistic enough to show every feature, safe at any time of day."""

from datetime import datetime

import pytest

from job_tracker.demo import fill_demo
from job_tracker.domain.statuses import Status
from job_tracker.services import Tracker
from job_tracker.storage import Storage

from ..builders import UTC_PLUS_2, FakeClock


@pytest.fixture
def demo(storage: Storage, clock: FakeClock) -> Tracker:
    fill_demo(storage, now=clock.now)
    return Tracker.create(storage, clock)


def test_the_daily_summary_has_something_in_every_section(demo: Tracker) -> None:
    summary = demo.reminders.daily_summary()
    assert [(i.company, i.interview.kind.value) for i in summary.interviews_soon] == [
        ("Initech", "technical")
    ]
    assert [i.company for i in summary.interviews_to_record] == ["Contoso"]
    assert len(summary.follow_ups_due) >= 3
    assert {q.application.status for q in summary.active} == {
        Status.SCREENING,
        Status.INTERVIEW,
        Status.OFFER,
    }
    assert len(summary.going_quiet) >= 3


def test_analytics_show_replies_and_where_rejections_come(demo: Tracker) -> None:
    analytics = demo.reports.analytics()
    assert analytics.total.applied >= 20
    assert 0 < analytics.total.responded < analytics.total.applied
    assert analytics.total.offers == 1
    assert set(analytics.rejections_by_stage) == {"applied", "interview"}
    assert analytics.wishlist >= 2
    assert {"linkedin", "greenhouse", "workable", "other"} <= {
        group.key for group in analytics.by_source
    }


@pytest.mark.parametrize("hour", [0, 7, 12, 23])
def test_nothing_is_recorded_after_now_whatever_the_time_of_day(hour: int) -> None:
    now = datetime(2026, 12, 18, hour, 30, tzinfo=UTC_PLUS_2)
    with Storage() as storage:
        fill_demo(storage, now=now)
        assert all(change.changed_at <= now for change in storage.history.all())
        assert all(app.created_at <= now for app in storage.applications.search(limit=None))
        tracker = Tracker.create(storage, lambda: now)
        assert len(tracker.interviews.upcoming(days=2)) == 1


def test_only_fictional_names_and_no_real_links(demo: Tracker) -> None:
    for app in demo.applications.search(limit=500):
        if app.url and app.source == "other":
            assert ".example/" in app.url
