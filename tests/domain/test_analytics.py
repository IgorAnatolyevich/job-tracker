"""Response analytics over a small search whose every number can be counted by hand.

1. sent Dec 1, screening Dec 4, rejected Dec 10 (recorded while tracking);
2. sent Dec 1, still waiting;
3. sent Dec 2, imported already rejected: a reply, but with no timing;
4. on the wishlist.
"""

from datetime import date

import pytest

from job_tracker.domain.analytics import Analytics, Period, build_analytics
from job_tracker.domain.statuses import Status

from ..builders import UTC_PLUS_2, application, at, change

APPS = [
    application(Status.REJECTED, app_id=1, source="linkedin", tags=["java"]),
    application(Status.APPLIED, app_id=2, source="linkedin"),
    application(Status.REJECTED, app_id=3, applied_on=date(2026, 12, 2)),
    application(Status.WISHLIST, app_id=4, applied_on=None),
]
HISTORY = [
    change(1, at(1, 9), None, Status.APPLIED),
    change(1, at(4, 10), Status.APPLIED, Status.SCREENING),
    change(1, at(10, 10), Status.SCREENING, Status.REJECTED),
    change(2, at(1, 9), None, Status.APPLIED),
    change(3, at(5, 9), None, Status.REJECTED),
    change(4, at(1, 9), None, Status.WISHLIST),
]


def _analytics(period: Period = Period.WEEK, applied_from: date | None = None) -> Analytics:
    return build_analytics(
        APPS,
        HISTORY,
        today=date(2026, 12, 18),
        tz=UTC_PLUS_2,
        period=period,
        applied_from=applied_from,
    )


def test_totals_count_sent_applications_and_any_reply() -> None:
    result = _analytics()
    assert (result.total.applied, result.total.responded, result.total.interviews) == (3, 2, 0)
    assert result.total.response_rate == pytest.approx(0.667)
    assert result.by_status == {"applied": 1, "rejected": 2}
    assert result.wishlist == 1


def test_timing_leaves_out_replies_imported_without_dates() -> None:
    result = _analytics()
    assert (result.first_response_days.count, result.first_response_days.median_days) == (1, 3.0)
    assert result.days_in_stage["applied"].max_days == 3
    assert result.days_in_stage["screening"].max_days == 6
    assert (result.awaiting_reply.count, result.awaiting_reply.max_days) == (1, 17)


def test_rejections_by_the_stage_they_came_in() -> None:
    assert _analytics().rejections_by_stage == {"screening": 1, "unknown": 1}


def test_groups_by_source_tag_and_week() -> None:
    result = _analytics()
    assert [(g.key, g.applied) for g in result.by_source] == [("linkedin", 2), ("none", 1)]
    assert [(g.key, g.applied) for g in result.by_tag] == [("java", 1)]
    assert [(g.key, g.applied) for g in result.by_period] == [("2026-11-30", 3)]  # from Monday
    monthly = _analytics(period=Period.MONTH).by_period
    assert [g.key for g in monthly] == ["2026-12-01"]


def test_a_date_range_limits_what_is_counted() -> None:
    result = _analytics(applied_from=date(2026, 12, 2))
    assert result.total.applied == 1
    assert result.wishlist == 1  # the wishlist is not dated, so it is always shown
