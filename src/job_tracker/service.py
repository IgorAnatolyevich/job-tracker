"""Business rules. Storage knows how to save things; this layer decides what is allowed."""

from collections.abc import Callable
from datetime import date, datetime, timedelta

from .errors import DuplicateApplicationError, InvalidTransitionError
from .models import (
    OPEN_STATUSES,
    TERMINAL_STATUSES,
    Application,
    FunnelStats,
    NewApplication,
    Note,
    PostingStatus,
    Status,
    StatusChange,
)
from .storage import Storage

Clock = Callable[[], datetime]


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


class TrackerService:
    def __init__(self, storage: Storage, clock: Clock = local_now) -> None:
        self._storage = storage
        self._clock = clock

    def _today(self) -> date:
        return self._clock().date()

    # -- commands ------------------------------------------------------------------------

    def add_application(self, new: NewApplication, *, allow_duplicate: bool = False) -> Application:
        if not allow_duplicate:
            existing = self._storage.find_by_company_role(new.company, new.role)
            if existing:
                raise DuplicateApplicationError(
                    f"{existing[0].company} / {existing[0].role} is already tracked "
                    f"(id {existing[0].id}); pass allow_duplicate to add it anyway"
                )
        return self._storage.add(new, now=self._clock())

    def change_status(self, app_id: int, status: Status, note: str | None = None) -> Application:
        current = self._storage.get(app_id)
        if status is current.status:
            raise InvalidTransitionError(f"application {app_id} is already {status.value}")
        if current.status in TERMINAL_STATUSES:
            raise InvalidTransitionError(
                f"application {app_id} is {current.status.value}; a finished application "
                "cannot change status"
            )
        if status is Status.WISHLIST:
            raise InvalidTransitionError("an application cannot go back to the wishlist")

        now = self._clock()
        applied_on = self._today() if current.status is Status.WISHLIST else None
        updated = self._storage.set_status(app_id, status, now=now, applied_on=applied_on)
        if status in TERMINAL_STATUSES and updated.follow_up_on is not None:
            updated = self._storage.set_follow_up(app_id, None, now=now)
        if note:
            self._storage.add_note(app_id, note, now=now)
        return updated

    def add_note(self, app_id: int, text: str) -> Note:
        return self._storage.add_note(app_id, text, now=self._clock())

    def set_follow_up(self, app_id: int, on: date | None) -> Application:
        return self._storage.set_follow_up(app_id, on, now=self._clock())

    def set_posting_status(self, app_id: int, posting_status: PostingStatus) -> Application:
        return self._storage.set_posting_status(
            app_id, posting_status, checked_on=self._today(), now=self._clock()
        )

    # -- queries -------------------------------------------------------------------------

    def get(self, app_id: int) -> Application:
        return self._storage.get(app_id)

    def details(self, app_id: int) -> tuple[Application, list[Note], list[StatusChange]]:
        return (
            self._storage.get(app_id),
            self._storage.notes(app_id),
            self._storage.history(app_id),
        )

    def search(
        self,
        *,
        status: Status | None = None,
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        limit: int = 50,
    ) -> list[Application]:
        return self._storage.search(
            statuses=[status] if status else None,
            company=company,
            tag=tag,
            posting_status=posting_status,
            limit=limit,
        )

    def follow_ups_due(self, within_days: int = 0) -> list[Application]:
        """Open applications whose follow-up date is today (or within the next N days)."""
        horizon = self._today() + timedelta(days=max(0, within_days))
        return self._storage.search(
            statuses=sorted(OPEN_STATUSES),
            follow_up_on_or_before=horizon,
            limit=500,
        )

    def stale_applications(self, days: int = 14) -> list[Application]:
        """Applied or in screening, with no status change for at least N days."""
        cutoff = self._clock() - timedelta(days=max(1, days))
        return self._storage.stale(
            [Status.APPLIED, Status.SCREENING], last_change_on_or_before=cutoff
        )

    def funnel_stats(self) -> FunnelStats:
        by_status, applied, responded = self._storage.funnel_counts()
        rate = round(responded / applied, 3) if applied else 0.0
        return FunnelStats(
            applied=applied, responded=responded, response_rate=rate, by_status=by_status
        )
