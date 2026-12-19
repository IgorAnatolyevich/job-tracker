"""What every service shares: the storage, the clock, the settings, and time helpers."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, tzinfo

from ..domain.models import Interview
from ..storage import Storage

Clock = Callable[[], datetime]


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


@dataclass(frozen=True)
class ServiceContext:
    storage: Storage
    clock: Clock = local_now
    # Days until an automatic follow-up; None turns automatic follow-ups off.
    follow_up_days: int | None = None

    def now(self) -> datetime:
        return self.clock()

    def today(self) -> date:
        return self.clock().date()

    @property
    def tz(self) -> tzinfo | None:
        return self.clock().tzinfo

    def aware(self, moment: datetime) -> datetime:
        """A time without a timezone is the user's local time."""
        return moment if moment.tzinfo else moment.replace(tzinfo=self.tz)

    def start_of(self, day: date) -> datetime:
        return datetime.combine(day, time(0, 0), tzinfo=self.tz)

    def local(self, interview: Interview) -> Interview:
        """The interview with its start in the user's timezone, as people read it."""
        local = interview.scheduled_at.astimezone(self.tz)
        return interview.model_copy(update={"scheduled_at": local})
