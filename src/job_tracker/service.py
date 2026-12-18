"""Business rules. Storage knows how to save things; this layer decides what is allowed.

Every command that checks something and then writes runs inside ``storage.atomic()``, so the
check still holds when the write happens, even with concurrent tool calls.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, Field, ValidationError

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
DEFAULT_FOLLOW_UP_DAYS = 7
DEFAULT_QUIET_DAYS = 14

# The next move is the company's: worth a follow-up reminder.
WAITING_STATUSES = frozenset({Status.APPLIED, Status.SCREENING, Status.INTERVIEW, Status.OFFER})
# Conversations already under way.
ACTIVE_STATUSES = frozenset({Status.SCREENING, Status.INTERVIEW, Status.OFFER})
# Statuses an application can be ghosted from.
GHOSTABLE_STATUSES = frozenset({Status.APPLIED, Status.SCREENING, Status.INTERVIEW})


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


@dataclass
class ImportResult:
    created: list[Application] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (index, reason)


class QuietApplication(BaseModel):
    application: Application
    last_activity: date = Field(
        description="Last recorded status change, or the application date if none since"
    )
    quiet_days: int = Field(description="Days since last_activity")


class GhostResult(BaseModel):
    marked: list[Application]
    skipped: list[tuple[int, str]] = Field(description="(application id, reason)")


class DailySummary(BaseModel):
    today: date
    follow_ups_due: list[Application] = Field(
        description="Open applications whose follow-up date is today or overdue"
    )
    active: list[QuietApplication] = Field(
        description="Screening, interview or offer: conversations under way, quietest first"
    )
    going_quiet: list[QuietApplication] = Field(
        description="Applied, screening or interview with no news for quiet_days or more; "
        "candidates for mark_ghosted"
    )
    waiting_for_reply: int = Field(description="Applications in 'applied'")
    quiet_days: int


def _clean_note(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise InvalidInputError("note text must not be empty")
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise InvalidInputError(f"note is longer than {MAX_NOTE_LENGTH} characters")
    return cleaned


class TrackerService:
    def __init__(
        self,
        storage: Storage,
        clock: Clock = local_now,
        *,
        follow_up_days: int | None = DEFAULT_FOLLOW_UP_DAYS,
    ) -> None:
        """``follow_up_days``: plan a follow-up this many days after an application is sent or
        moves forward. ``None`` or 0 turns automatic follow-ups off."""
        if follow_up_days is not None and follow_up_days < 0:
            raise ValueError("follow_up_days must not be negative")
        self._storage = storage
        self._clock = clock
        self._follow_up_days = follow_up_days or None

    def _today(self) -> date:
        return self._clock().date()

    def _planned_follow_up(self, base: date, existing: date | None) -> date | None:
        """The automatic follow-up date, unless a later one is already planned."""
        if self._follow_up_days is None:
            return existing
        planned = base + timedelta(days=self._follow_up_days)
        return existing if existing is not None and existing > planned else planned

    # -- commands ------------------------------------------------------------------------

    def add_application(self, new: NewApplication, *, allow_duplicate: bool = False) -> Application:
        with self._storage.atomic():
            if not allow_duplicate:
                self._refuse_duplicates(new)
            status = new.resolved_status
            if new.applied_on is None and status not in UNSENT_STATUSES:
                # Recorded past the wishlist without a date: it was sent no later than today.
                new = new.model_copy(update={"applied_on": self._today()})
            if new.follow_up_on is None and status in WAITING_STATUSES:
                base = new.applied_on if status is Status.APPLIED and new.applied_on else None
                follow_up = self._planned_follow_up(base or self._today(), None)
                new = new.model_copy(update={"follow_up_on": follow_up})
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
            if status in WAITING_STATUSES:
                follow_up = self._planned_follow_up(self._today(), updated.follow_up_on)
            else:  # finished or ghosted: nothing to wait for (a nudge can be set explicitly)
                follow_up = None
            if follow_up != updated.follow_up_on:
                updated = self._storage.set_follow_up(app_id, follow_up, now=now)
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

    def _quiet(self, statuses: frozenset[Status], min_days: int = 0) -> list[QuietApplication]:
        """Applications in the given statuses, by days since their last news, quietest first.

        Last news is the latest recorded status change. The entry written when an application
        is added does not count: an application imported a week after it was sent has been
        quiet since the application date, not since the import.
        """
        now = self._clock()
        today = now.date()
        changes: dict[int, list[StatusChange]] = {}
        for change in self._storage.all_history():
            if change.from_status is not None:
                changes.setdefault(change.application_id, []).append(change)
        found = []
        for app in self._storage.search(statuses=sorted(statuses), limit=None):
            recorded = changes.get(app.id)
            if recorded:
                last = max(c.changed_at for c in recorded).astimezone(now.tzinfo).date()
            else:
                last = app.applied_on or app.created_at.astimezone(now.tzinfo).date()
            quiet_days = (today - last).days
            if quiet_days >= min_days:
                found.append(
                    QuietApplication(application=app, last_activity=last, quiet_days=quiet_days)
                )
        return sorted(found, key=lambda q: (-q.quiet_days, q.application.id))

    def stale_applications(self, days: int = DEFAULT_QUIET_DAYS) -> list[Application]:
        """Applied or in screening, with no news for at least N days, quietest first."""
        if days < 1:
            raise InvalidInputError("days must be at least 1")
        quiet = self._quiet(frozenset({Status.APPLIED, Status.SCREENING}), days)
        return [q.application for q in quiet]

    def ghost_candidates(self, days: int = DEFAULT_QUIET_DAYS) -> list[QuietApplication]:
        """Applied, screening or interview with no news for at least N days."""
        if days < 1:
            raise InvalidInputError("days must be at least 1")
        return self._quiet(GHOSTABLE_STATUSES, days)

    def mark_ghosted(self, app_ids: Sequence[int], days: int = DEFAULT_QUIET_DAYS) -> GhostResult:
        """Mark the given applications ghosted, if they are still quiet for N days.

        Ids that are no longer candidates (a reply came, a status changed) are skipped with a
        reason, so a list taken from ghost_candidates a while ago is safe to pass.
        """
        if not app_ids:
            raise InvalidInputError("give the ids to mark, as listed by the preview")
        marked: list[Application] = []
        skipped: list[tuple[int, str]] = []
        with self._storage.atomic():
            candidates = {q.application.id: q for q in self.ghost_candidates(days)}
            for app_id in dict.fromkeys(app_ids):
                quiet = candidates.get(app_id)
                if quiet is None:
                    skipped.append(
                        (app_id, f"not in applied/screening/interview with {days}+ quiet days")
                    )
                    continue
                note = f"Marked ghosted: no news for {quiet.quiet_days} days"
                marked.append(self.change_status(app_id, Status.GHOSTED, note))
        return GhostResult(marked=marked, skipped=skipped)

    def daily_summary(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> DailySummary:
        """What needs attention today."""
        if quiet_days < 1:
            raise InvalidInputError("quiet_days must be at least 1")
        return DailySummary(
            today=self._today(),
            follow_ups_due=self.follow_ups_due(),
            active=self._quiet(ACTIVE_STATUSES),
            going_quiet=self.ghost_candidates(quiet_days),
            waiting_for_reply=len(self._storage.search(statuses=[Status.APPLIED], limit=None)),
            quiet_days=quiet_days,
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
