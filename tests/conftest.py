"""Fixtures every test can ask for: a clock, an in-memory storage, a tracker over both."""

from collections.abc import Iterator

import pytest

from job_tracker.services import Tracker
from job_tracker.storage import Storage

from .builders import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def storage() -> Iterator[Storage]:
    with Storage() as store:
        yield store


@pytest.fixture
def tracker(storage: Storage, clock: FakeClock) -> Tracker:
    return Tracker.create(storage, clock)
