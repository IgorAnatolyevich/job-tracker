from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest

from job_tracker.service import TrackerService
from job_tracker.storage import Storage

UTC_PLUS_2 = timezone(timedelta(hours=2))


class FakeClock:
    """A controllable clock so tests never depend on the real time."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 18, 12, 0, tzinfo=UTC_PLUS_2))


@pytest.fixture
def storage() -> Iterator[Storage]:
    with Storage() as store:
        yield store


@pytest.fixture
def service(storage: Storage, clock: FakeClock) -> TrackerService:
    return TrackerService(storage, clock)
