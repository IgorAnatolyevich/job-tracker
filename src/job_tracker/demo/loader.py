"""Loading the demo search: replayed through the services with the clock moved to each event.

So the history, the automatic follow-ups and the analytics come out exactly as if the search
had been tracked live.
"""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta, tzinfo
from functools import partial

from ..domain.models import InterviewChanges, NewApplication, NewInterview
from ..domain.reminders import DEFAULT_FOLLOW_UP_DAYS
from ..services import Tracker, local_now
from ..storage import Storage
from .script import Action, AddNote, ChangeStatus, DemoApp, Record, Schedule, script

# Wishlist entries were saved this many days before "today".
_WISHLIST_DAYS_AGO = 40
_ADDED_AT_HOUR = 9


class _Clock:
    """The time the services see; moved forward event by event."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class _Replay:
    """Applies the script's events to a tracker."""

    def __init__(self, tracker: Tracker, today: date, tz: tzinfo | None) -> None:
        self._tracker = tracker
        self._today = today
        self._tz = tz
        self._ids: dict[str, int] = {}
        self._meetings: dict[str, int] = {}

    def at(self, days_ago: int, hour: int) -> datetime:
        day = self._today - timedelta(days=days_ago)
        return datetime.combine(day, time(hour % 24), tzinfo=self._tz)

    def add(self, app: DemoApp) -> None:
        applied_on = None if app.applied is None else self._today - timedelta(days=app.applied)
        new = NewApplication(
            company=app.company, role=app.role, url=app.url, applied_on=applied_on, tags=app.tags
        )
        self._ids[app.key] = self._tracker.applications.add(new).id

    def apply(self, key: str, action: Action) -> None:
        app_id = self._ids[key]
        match action:
            case ChangeStatus(status, note):
                self._tracker.applications.change_status(app_id, status, note)
            case AddNote(text):
                self._tracker.applications.add_note(app_id, text)
            case Schedule() as booking:
                self._meetings[booking.name] = self._book(app_id, booking)
            case Record() as record:
                changes = InterviewChanges(outcome=record.outcome, notes=record.notes)
                self._tracker.interviews.update(self._meetings[record.name], changes)

    def _book(self, app_id: int, booking: Schedule) -> int:
        """Schedule the meeting; returns its id, to record how it went later."""
        new = NewInterview(
            scheduled_at=self.at(booking.days_ago, booking.hour),
            kind=booking.kind,
            duration_minutes=booking.minutes,
            with_whom=booking.with_whom,
            location=booking.location,
        )
        return self._tracker.interviews.schedule(app_id, new).interview.id


def fill_demo(storage: Storage, *, now: datetime | None = None) -> None:
    """Fill an empty storage with the demo search, dated so that ``now`` is "today"."""
    now = now or local_now()
    clock = _Clock(now)
    replay = _Replay(Tracker.create(storage, clock), now.date(), now.tzinfo)
    latest = now - timedelta(minutes=1)  # nothing in the history may come after "now"
    for when, step in _timeline(replay):
        clock.now = min(when, latest)
        step()
    clock.now = now


def _timeline(replay: _Replay) -> list[tuple[datetime, Callable[[], None]]]:
    """Every step of the script in time order; same-time steps keep the script's order."""
    steps: list[tuple[datetime, int, Callable[[], None]]] = []
    for order, app in enumerate(script()):
        added_days_ago = _WISHLIST_DAYS_AGO if app.applied is None else app.applied
        steps.append((replay.at(added_days_ago, _ADDED_AT_HOUR), order, partial(replay.add, app)))
        for days_ago, hour, action in app.events:
            steps.append((replay.at(days_ago, hour), order, partial(replay.apply, app.key, action)))
    return [(when, step) for when, _, step in sorted(steps, key=lambda s: (s[0], s[1]))]


def demo_tracker(*, follow_up_days: int | None = DEFAULT_FOLLOW_UP_DAYS) -> Tracker:
    """A tracker over a fresh in-memory demo database, running on the real clock."""
    storage = Storage(":memory:")
    fill_demo(storage)
    return Tracker.create(storage, follow_up_days=follow_up_days)
