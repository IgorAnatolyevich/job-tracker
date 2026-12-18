"""Business rules. Storage knows how to save things; this layer decides what is allowed.

Every command that checks something and then writes runs inside ``storage.atomic()``, so the
check still holds when the write happens, even with concurrent tool calls.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import ValidationError

from .analytics import Analytics, Period, build_analytics
from .errors import (
    DuplicateApplicationError,
    InvalidInputError,
    InvalidTransitionError,
    NotAllowedError,
    TrackerError,
    format_validation_error,
)
from .models import (
    MAX_NOTE_LENGTH,
    OPEN_STATUSES,
    RESPONDED_STATUSES,
    SENT_ONLY_STATUSES,
    TERMINAL_STATUSES,
    UNSENT_STATUSES,
    Application,
    FunnelStats,
    ImportItem,
    NewApplication,
    Note,
    PostingStatus,
    Status,
    StatusChange,
)
from .storage import Storage

Clock = Callable[[], datetime]

MAX_SEARCH_LIMIT = 500


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


@dataclass
class ImportResult:
    created: list[Application] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (index, reason)


def _clean_note(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise InvalidInputError("note text must not be empty")
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise InvalidInputError(f"note is longer than {MAX_NOTE_LENGTH} characters")
    return cleaned


class TrackerService:
    def __init__(self, storage: Storage, clock: Clock = local_now) -> None:
        self._storage = storage
        self._clock = clock

    def _today(self) -> date:
        return self._clock().date()

    # -- commands ------------------------------------------------------------------------

    def add_application(self, new: NewApplication, *, allow_duplicate: bool = False) -> Application:
        with self._storage.atomic():
            if not allow_duplicate:
                self._refuse_duplicates(new)
            if new.applied_on is None and new.resolved_status not in UNSENT_STATUSES:
                # Recorded past the wishlist without a date: it was sent no later than today.
                new = new.model_copy(update={"applied_on": self._today()})
            return self._storage.add(new, now=self._clock())

    def _refuse_duplicates(self, new: NewApplication) -> None:
        existing = self._storage.find_by_company_role(new.company, new.role)
        if existing:
            first = existing[0]
            raise DuplicateApplicationError(
                f"{first.company} / {first.role} is already tracked (id {first.id}); "
                "pass allow_duplicate to add it anyway"
            )
        if new.url:
            same_posting = self._storage.find_by_url(new.url)
            if same_posting:
                first = same_posting[0]
                raise DuplicateApplicationError(
                    f"this posting ({new.url}) is already tracked as {first.company} / "
                    f"{first.role} (id {first.id}); pass allow_duplicate to add it anyway"
                )

    def add_applications(self, items: Sequence[Mapping[str, Any]]) -> ImportResult:
        """Add many applications. Invalid entries and duplicates are skipped with a reason.

        The batch is one transaction: an unexpected error stores nothing at all, so the
        caller never has to guess which entries made it in.
        """
        result = ImportResult()
        with self._storage.atomic():
            for index, raw in enumerate(items):
                try:
                    item = ImportItem.model_validate(raw)
                    created = self.add_application(
                        item.to_new_application(), allow_duplicate=item.allow_duplicate
                    )
                except ValidationError as exc:
                    result.skipped.append((index, format_validation_error(exc)))
                except TrackerError as exc:
                    result.skipped.append((index, str(exc)))
                else:
                    result.created.append(created)
        return result

    def change_status(self, app_id: int, status: Status, note: str | None = None) -> Application:
        note_text = _clean_note(note) if note and note.strip() else None
        with self._storage.atomic():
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
            if current.status is Status.WISHLIST and status in SENT_ONLY_STATUSES:
                raise InvalidTransitionError(
                    f"application {app_id} is still on the wishlist, so it cannot be "
                    f"{status.value}; mark it applied first"
                )

            now = self._clock()
            sending = current.applied_on is None and status not in UNSENT_STATUSES
            applied_on = self._today() if sending else None
            updated = self._storage.set_status(app_id, status, now=now, applied_on=applied_on)
            if status in TERMINAL_STATUSES and updated.follow_up_on is not None:
                updated = self._storage.set_follow_up(app_id, None, now=now)
            if note_text:
                self._storage.add_note(app_id, note_text, now=now)
            return updated

    def set_reply_date(self, app_id: int, replied_at: datetime) -> list[StatusChange]:
        """Record when the reply came for an application imported already answered.

        Such an application's history starts directly in its reply status, recorded at import
        time. This splits it into "applied" (on the application date) and the reply (at
        ``replied_at``), so analytics can measure how long the reply took. Returns the new
        history.
        """
        if replied_at.tzinfo is None:
            raise InvalidInputError("replied_at needs a timezone, e.g. 2026-12-14T08:00:00+02:00")
        now = self._clock()
        with self._storage.atomic():
            app = self._storage.get(app_id)
            history = self._storage.history(app_id)
            first = history[0]
            imported_reply = first.from_status is None and first.to_status in RESPONDED_STATUSES
            if not imported_reply or app.applied_on is None:
                raise NotAllowedError(
                    f"application {app_id} did not start out answered, so its history already "
                    "shows when replies came; use update_status for new changes"
                )
            if replied_at > now:
                raise InvalidInputError("replied_at is in the future")
            if replied_at.astimezone(now.tzinfo).date() < app.applied_on:
                raise InvalidInputError(
                    f"replied_at is before the application date {app.applied_on.isoformat()}"
                )
            if len(history) > 1 and replied_at > history[1].changed_at:
                raise InvalidInputError(
                    "replied_at is after the next recorded status change "
                    f"({history[1].changed_at.isoformat()})"
                )
            applied_at = datetime.combine(app.applied_on, time(0, 0), tzinfo=now.tzinfo)
            self._storage.split_imported_reply(app_id, applied_at=applied_at, replied_at=replied_at)
            return self._storage.history(app_id)

    def add_note(self, app_id: int, text: str) -> Note:
        return self._storage.add_note(app_id, _clean_note(text), now=self._clock())

    def set_follow_up(self, app_id: int, on: date | None) -> Application:
        with self._storage.atomic():
            current = self._storage.get(app_id)
            if on is not None and current.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {current.status.value}; a finished application "
                    "has nothing to follow up"
                )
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
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise InvalidInputError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
        return self._storage.search(
            statuses=[status] if status else None,
            company=company,
            tag=tag,
            posting_status=posting_status,
            limit=limit,
        )

    def follow_ups_due(self, within_days: int = 0) -> list[Application]:
        """Open applications whose follow-up date is today or earlier (or within N days)."""
        if within_days < 0:
            raise InvalidInputError("within_days must not be negative")
        horizon = self._today() + timedelta(days=within_days)
        return self._storage.search(
            statuses=sorted(OPEN_STATUSES), follow_up_on_or_before=horizon, limit=None
        )

    def stale_applications(self, days: int = 14) -> list[Application]:
        """Applied or in screening, with no status change for at least N days."""
        if days < 1:
            raise InvalidInputError("days must be at least 1")
        cutoff = self._clock() - timedelta(days=days)
        return self._storage.stale(
            [Status.APPLIED, Status.SCREENING], last_change_on_or_before=cutoff
        )

    def analytics(
        self,
        *,
        applied_from: date | None = None,
        applied_to: date | None = None,
        period: Period = Period.WEEK,
    ) -> Analytics:
        if applied_from and applied_to and applied_from > applied_to:
            raise InvalidInputError("applied_from must not be after applied_to")
        try:
            period = Period(period)
        except ValueError:
            raise InvalidInputError("period must be 'week' or 'month'") from None
        now = self._clock()
        return build_analytics(
            self._storage.search(limit=None),
            self._storage.all_history(),
            today=now.date(),
            tz=now.tzinfo,
            period=period,
            applied_from=applied_from,
            applied_to=applied_to,
        )

    def funnel_stats(self) -> FunnelStats:
        by_status, applied, responded = self._storage.funnel_counts()
        rate = round(responded / applied, 3) if applied else 0.0
        return FunnelStats(
            applied=applied, responded=responded, response_rate=rate, by_status=by_status
        )
