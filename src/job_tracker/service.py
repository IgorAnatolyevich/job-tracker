"""Business rules. Storage knows how to save things; this layer decides what is allowed.

The service orchestrates: it checks a command against the lifecycle rules (``statuses``),
asks the pure modules (``reminders``, ``interviews``, ``analytics``) what follows, and stores
the result.
Every command that checks something and then writes runs inside ``storage.atomic()``, so the
check still holds when the write happens, even with concurrent tool calls.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import export, interviews, reminders
from .analytics import Analytics, Period, build_analytics
from .errors import (
    DuplicateApplicationError,
    InvalidInputError,
    NotAllowedError,
    TrackerError,
    format_validation_error,
)
from .models import (
    MAX_NOTE_LENGTH,
    Application,
    ApplicationDetails,
    ImportItem,
    ImportResult,
    Interview,
    InterviewKind,
    InterviewOutcome,
    InterviewWithApplication,
    NewApplication,
    Note,
    PostingStatus,
    SkippedItem,
    StatusChange,
)
from .reminders import (
    DEFAULT_FOLLOW_UP_DAYS,
    DEFAULT_QUIET_DAYS,
    DailySummary,
    GhostResult,
    QuietApplication,
    SkippedId,
)
from .statuses import (
    ACTIVE_STATUSES,
    GHOSTABLE_STATUSES,
    OPEN_STATUSES,
    RESPONDED_STATUSES,
    TERMINAL_STATUSES,
    UNSENT_STATUSES,
    Status,
    check_transition,
)
from .storage import Storage

Clock = Callable[[], datetime]

MAX_SEARCH_LIMIT = 500
# One import is one transaction holding the write lock; keep it short.
MAX_IMPORT_ITEMS = 500


def local_now() -> datetime:
    """Timezone-aware current time in the machine's local timezone."""
    return datetime.now().astimezone()


def _clean_note(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise InvalidInputError("note text must not be empty")
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise InvalidInputError(f"note is longer than {MAX_NOTE_LENGTH} characters")
    return cleaned


MAX_INTERVIEW_FIELD_LENGTH = 500
MAX_INTERVIEW_MINUTES = 24 * 60


def _clean_text(value: str | None, name: str, limit: int) -> str | None:
    """Strip an optional free-text field; blank means none."""
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise InvalidInputError(f"{name} is longer than {limit} characters")
    return cleaned


def _check_duration(minutes: int | None) -> None:
    if minutes is not None and not 1 <= minutes <= MAX_INTERVIEW_MINUTES:
        raise InvalidInputError(f"duration_minutes must be between 1 and {MAX_INTERVIEW_MINUTES}")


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

    def _local(self, interview: Interview) -> Interview:
        """The interview with its start in the user's timezone, as people read it."""
        local = interview.scheduled_at.astimezone(self._clock().tzinfo)
        return interview.model_copy(update={"scheduled_at": local})

    def _aware(self, moment: datetime) -> datetime:
        """A time without a timezone is the user's local time."""
        return moment if moment.tzinfo else moment.replace(tzinfo=self._clock().tzinfo)

    def _start_of(self, day: date) -> datetime:
        return datetime.combine(day, time(0, 0), tzinfo=self._clock().tzinfo)

    def _replan_follow_up(self, app: Application, *, now: datetime) -> Application:
        """Store the follow-up the application should have in its (new) status."""
        target, auto = reminders.follow_up_after_change(
            app, today=now.date(), days=self._follow_up_days
        )
        if (target, auto) == (app.follow_up_on, app.follow_up_auto):
            return app
        return self._storage.set_follow_up(app.id, target, now=now, auto=auto)

    # -- commands ------------------------------------------------------------------------

    def add_application(self, new: NewApplication, *, allow_duplicate: bool = False) -> Application:
        with self._storage.atomic():
            if not allow_duplicate:
                self._refuse_duplicates(new)
            status = new.resolved_status
            if new.applied_on is None and status not in UNSENT_STATUSES:
                # Recorded past the wishlist without a date: it was sent no later than today.
                new = new.model_copy(update={"applied_on": self._today()})
            auto = False
            if new.follow_up_on is None:
                follow_up = reminders.initial_follow_up(
                    status, new.applied_on, today=self._today(), days=self._follow_up_days
                )
                new = new.model_copy(update={"follow_up_on": follow_up})
                auto = follow_up is not None
            return self._storage.add(new, now=self._clock(), follow_up_auto=auto)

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
        if len(items) > MAX_IMPORT_ITEMS:
            raise InvalidInputError(
                f"at most {MAX_IMPORT_ITEMS} applications per call; split the list"
            )
        result = ImportResult()
        with self._storage.atomic():
            for index, raw in enumerate(items):
                try:
                    item = ImportItem.model_validate(raw)
                    created = self.add_application(
                        item.to_new_application(), allow_duplicate=item.allow_duplicate
                    )
                except ValidationError as exc:
                    reason = format_validation_error(exc)
                    result.skipped.append(SkippedItem(index=index, reason=reason))
                except TrackerError as exc:
                    result.skipped.append(SkippedItem(index=index, reason=str(exc)))
                else:
                    result.created.append(created)
        return result

    def change_status(self, app_id: int, status: Status, note: str | None = None) -> Application:
        note_text = _clean_note(note) if note and note.strip() else None
        with self._storage.atomic():
            current = self._storage.get(app_id)
            check_transition(app_id, current.status, status)
            now = self._clock()
            sending = current.applied_on is None and status not in UNSENT_STATUSES
            applied_on = self._today() if sending else None
            updated = self._storage.set_status(app_id, status, now=now, applied_on=applied_on)
            updated = self._replan_follow_up(updated, now=now)
            if note_text:
                self._storage.add_note(app_id, note_text, now=now)
            return updated

    def undo_status_change(self, app_id: int) -> tuple[Application, StatusChange]:
        """Take back the latest status change, made by mistake.

        The change disappears from the history, as if it never happened, and the
        application returns to its previous status. Notes stay. Returns the application and
        the change that was undone.
        """
        with self._storage.atomic():
            self._storage.get(app_id)  # raises NotFoundError for unknown ids
            last = self._storage.history(app_id)[-1]
            if last.from_status is None:
                raise NotAllowedError(
                    f"application {app_id} has no status change to undo; its status is the one "
                    "it was added with"
                )
            now = self._clock()
            # Leaving the wishlist is what set the application date (a wishlist entry has none).
            self._storage.undo_last_change(
                app_id, clear_applied_on=last.from_status is Status.WISHLIST, now=now
            )
            restored = self._replan_follow_up(self._storage.get(app_id), now=now)
            return restored, last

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
            # Set by hand: automatic replanning leaves it alone from now on.
            return self._storage.set_follow_up(app_id, on, now=self._clock(), auto=False)

    def set_posting_status(self, app_id: int, posting_status: PostingStatus) -> Application:
        return self._storage.set_posting_status(
            app_id, posting_status, checked_on=self._today(), now=self._clock()
        )

    def schedule_interview(
        self,
        app_id: int,
        scheduled_at: datetime,
        kind: InterviewKind,
        *,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        notes: str | None = None,
    ) -> tuple[Interview, Application]:
        """Add a meeting to an application. Returns the meeting and the application.

        A meeting proves how far the application got: an HR call moves it to screening, any
        other named round to interview (only ever forward). After the meeting the next move
        is the company's, so an automatic follow-up is planned for some days after it.
        """
        _check_duration(duration_minutes)
        fields = {
            "with_whom": _clean_text(with_whom, "with_whom", MAX_INTERVIEW_FIELD_LENGTH),
            "location": _clean_text(location, "location", MAX_INTERVIEW_FIELD_LENGTH),
            "notes": _clean_text(notes, "notes", MAX_NOTE_LENGTH),
        }
        with self._storage.atomic():
            app = self._storage.get(app_id)
            if app.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {app.status.value}; a finished application gets "
                    "no new interviews"
                )
            now = self._clock()
            interview = self._local(
                self._storage.add_interview(
                    app_id,
                    scheduled_at=self._aware(scheduled_at),
                    kind=kind,
                    duration_minutes=duration_minutes,
                    now=now,
                    **fields,
                )
            )
            target = interviews.status_after_scheduling(app.status, kind)
            if target is not None:
                app = self.change_status(app_id, target)
            follow_up = interviews.follow_up_after_interview(
                app, interview, days=self._follow_up_days
            )
            if follow_up is not None:
                app = self._storage.set_follow_up(app_id, follow_up, now=now, auto=True)
            return interview, app

    def update_interview(
        self,
        interview_id: int,
        *,
        scheduled_at: datetime | None = None,
        kind: InterviewKind | None = None,
        duration_minutes: int | None = None,
        with_whom: str | None = None,
        location: str | None = None,
        outcome: InterviewOutcome | None = None,
        notes: str | None = None,
    ) -> Interview:
        """Reschedule a meeting, fix its details, or record how it went.

        Only the fields given change. A meeting can be marked completed once it has started.
        """
        _check_duration(duration_minutes)
        changes: dict[str, object] = {}
        if scheduled_at is not None:
            changes["scheduled_at"] = self._aware(scheduled_at)
        if kind is not None:
            changes["kind"] = kind
        if duration_minutes is not None:
            changes["duration_minutes"] = duration_minutes
        for name, value, limit in (
            ("with_whom", with_whom, MAX_INTERVIEW_FIELD_LENGTH),
            ("location", location, MAX_INTERVIEW_FIELD_LENGTH),
            ("notes", notes, MAX_NOTE_LENGTH),
        ):
            if value is not None:
                changes[name] = _clean_text(value, name, limit)
        if outcome is not None:
            changes["outcome"] = outcome
        if not changes:
            raise InvalidInputError("nothing to change: give at least one field")
        with self._storage.atomic():
            current = self._storage.get_interview(interview_id)
            starts = changes.get("scheduled_at", current.scheduled_at)
            now = self._clock()
            started = not isinstance(starts, datetime) or starts <= now
            if outcome is InterviewOutcome.COMPLETED and not started:
                raise InvalidInputError(
                    "this interview has not started yet, so it cannot be completed; "
                    "reschedule it first if the date is wrong"
                )
            return self._local(self._storage.update_interview(interview_id, changes, now=now))

    # -- queries -------------------------------------------------------------------------

    def get(self, app_id: int) -> Application:
        return self._storage.get(app_id)

    def details(self, app_id: int) -> ApplicationDetails:
        return ApplicationDetails(
            application=self._storage.get(app_id),
            notes=self._storage.notes(app_id),
            history=self._storage.history(app_id),
            interviews=[self._local(iv) for iv in self._storage.interviews(app_id=app_id)],
        )

    def _with_applications(self, found: Sequence[Interview]) -> list[InterviewWithApplication]:
        apps = {app.id: app for app in self._storage.search(limit=None)}
        return [
            InterviewWithApplication(
                interview=self._local(iv),
                company=apps[iv.application_id].company,
                role=apps[iv.application_id].role,
                status=apps[iv.application_id].status,
            )
            for iv in found
        ]

    def upcoming_interviews(self, days: int = 7) -> list[InterviewWithApplication]:
        """Scheduled meetings from the start of today through the next ``days`` days."""
        if not 0 <= days <= 366:
            raise InvalidInputError("days must be between 0 and 366")
        today = self._today()
        found = self._storage.interviews(
            start=self._start_of(today),
            end=self._start_of(today + timedelta(days=days + 1)),
            outcomes=[InterviewOutcome.SCHEDULED],
        )
        return self._with_applications(found)

    def interviews_to_record(self) -> list[InterviewWithApplication]:
        """Meetings that are over but still marked scheduled."""
        scheduled = self._storage.interviews(
            end=self._clock(), outcomes=[InterviewOutcome.SCHEDULED]
        )
        return self._with_applications(interviews.needing_outcome(scheduled, self._clock()))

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
        """Applications in the given statuses, by days since their last news, quietest first."""
        return reminders.quiet_applications(
            self._storage.search(statuses=sorted(statuses), limit=None),
            self._storage.all_history(),
            now=self._clock(),
            min_days=min_days,
        )

    def ghost_candidates(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> list[QuietApplication]:
        """Applied, screening or interview with no news for at least ``quiet_days`` days."""
        if quiet_days < 1:
            raise InvalidInputError("quiet_days must be at least 1")
        return self._quiet(GHOSTABLE_STATUSES, quiet_days)

    def mark_ghosted(
        self, app_ids: Sequence[int], quiet_days: int = DEFAULT_QUIET_DAYS
    ) -> GhostResult:
        """Mark the given applications ghosted, if they are still quiet for ``quiet_days``.

        Ids that are no longer candidates (a reply came, a status changed) are skipped with a
        reason, so a list taken from ghost_candidates a while ago is safe to pass.
        """
        if not app_ids:
            raise InvalidInputError("give the ids to mark, as listed by the preview")
        marked: list[Application] = []
        skipped: list[SkippedId] = []
        with self._storage.atomic():
            candidates = {q.application.id: q for q in self.ghost_candidates(quiet_days)}
            for app_id in dict.fromkeys(app_ids):
                quiet = candidates.get(app_id)
                if quiet is None:
                    reason = f"not in applied/screening/interview with {quiet_days}+ quiet days"
                    skipped.append(SkippedId(id=app_id, reason=reason))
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
            interviews_soon=self.upcoming_interviews(days=1),
            interviews_to_record=self.interviews_to_record(),
            follow_ups_due=self.follow_ups_due(),
            active=self._quiet(ACTIVE_STATUSES),
            going_quiet=self.ghost_candidates(quiet_days),
            waiting_for_reply=len(self._storage.search(statuses=[Status.APPLIED], limit=None)),
            quiet_days=quiet_days,
        )

    def export_csv(self, folder: Path) -> list[Path]:
        """Write every application and interview to CSV files in ``folder``."""
        apps = sorted(self._storage.search(limit=None), key=lambda a: a.id)
        meetings = [self._local(iv) for iv in self._storage.interviews()]
        return export.write_exports(folder, self._today(), apps, meetings)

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
            interviews=self._storage.interviews(),
        )
