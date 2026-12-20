"""What every service shares: the storage, the clock, the settings, and time helpers.

Times leave the services in the user's timezone, whatever the storage keeps (UTC): every
public service method is wrapped in ``localized``, and a test checks that none is missed.
"""

import functools
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, tzinfo
from typing import Any, Concatenate

from pydantic import BaseModel

from ..storage import Storage

Clock = Callable[[], datetime]


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


@dataclass(frozen=True)
class ServiceContext:
    """The storage, the clock and the settings, with the time helpers every service needs."""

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

    def localize[T](self, value: T) -> T:
        """``value`` with every timestamp in it moved to the user's timezone."""
        return _localize(value, self.tz)  # type: ignore[no-any-return]


def _localize(value: Any, tz: tzinfo | None) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(tz) if value.tzinfo else value
    if isinstance(value, BaseModel):
        updates = {}
        for name in type(value).model_fields:
            old = getattr(value, name)
            new = _localize(old, tz)
            if new is not old:
                updates[name] = new
        return value.model_copy(update=updates) if updates else value
    if isinstance(value, list | tuple):
        items = [_localize(item, tz) for item in value]
        changed = any(new is not old for new, old in zip(items, value, strict=True))
        return type(value)(items) if changed else value
    if isinstance(value, dict):
        pairs = {key: _localize(item, tz) for key, item in value.items()}
        changed = any(pairs[key] is not item for key, item in value.items())
        return pairs if changed else value
    return value


class Service:
    """Base of the services: the context they share, and its storage at hand."""

    def __init__(self, ctx: ServiceContext) -> None:
        self._ctx = ctx
        self._storage = ctx.storage

    @property
    def ctx(self) -> ServiceContext:
        return self._ctx


def localized[S: Service, **P, R](
    method: Callable[Concatenate[S, P], R],
) -> Callable[Concatenate[S, P], R]:
    """Return the method's result with its times in the user's timezone."""

    @functools.wraps(method)
    def wrapper(self: S, /, *args: P.args, **kwargs: P.kwargs) -> R:
        return self.ctx.localize(method(self, *args, **kwargs))

    wrapper.__localized__ = True  # type: ignore[attr-defined]
    return wrapper
