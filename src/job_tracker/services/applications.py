"""Applications: adding, the status lifecycle, notes and follow-up dates.

This service owns an application's status and follow-up date: other services change them
only through it, so every rule about them lives in one place. Each command that checks
something and then writes runs inside ``storage.atomic()``, so the check still holds at the
write, even with concurrent tool calls.
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from pydantic import BaseModel, Field, ValidationError, computed_field

from ..domain import reminders
from ..domain.applications import draft_application
from ..domain.errors import (
    DuplicateApplicationError,
    InvalidInputError,
    NotAllowedError,
    TrackerError,
)
from ..domain.models import (
    Application,
    ApplicationDraft,
    ImportItem,
    Interview,
    NewApplication,
    Note,
    PostingStatus,
    StatusChange,
    norm_key,
)
from ..domain.statuses import (
    RESPONDED_STATUSES,
    TERMINAL_STATUSES,
    UNSENT_STATUSES,
    Status,
    allowed_moves,
    check_transition,
)
from .context import ServiceContext, localized
from .inputs import clean_note, format_validation_error
from .limits import DEFAULT_SEARCH_LIMIT, MAX_IMPORT_ITEMS, MAX_SEARCH_LIMIT


class SkippedItem(BaseModel):
    index: int = Field(description="Position of the item in the list that was passed")
    reason: str
    duplicate_of: int | None = Field(
        default=None, description="Id of the application it duplicates, if that is the reason"
    )


class ImportResult(BaseModel):
    created: list[Application] = Field(default_factory=list)
    skipped: list[SkippedItem] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def created_count(self) -> int:
        return len(self.created)


class UndoResult(BaseModel):
    application: Application = Field(description="The application, back in its old status")
    undone: StatusChange = Field(description="The change that was taken back")


class ApplicationDetails(BaseModel):
    application: Application
    notes: list[Note]
    history: list[StatusChange]
    interviews: list[Interview]
    moves: list[Status] = Field(description="Statuses it may move to now")


class ApplicationService:
    def __init__(self, ctx: ServiceContext) -> None:
        self._ctx = ctx
        self._storage = ctx.storage

    @property
    def ctx(self) -> ServiceContext:
        return self._ctx

    # -- commands ------------------------------------------------------------------------

    @localized
    def add(self, new: NewApplication, *, allow_duplicate: bool = False) -> Application:
        draft = draft_application(
            new, today=self._ctx.today(), follow_up_days=self._ctx.follow_up_days
        )
        with self._storage.atomic():
            if not allow_duplicate:
                self._refuse_duplicates(draft)
            return self._storage.add(draft, now=self._ctx.now())

    def _refuse_duplicates(self, draft: ApplicationDraft) -> None:
        existing = self._storage.find_by_keys(draft.company_key, draft.role_key)
        if existing:
            first = existing[0]
            raise DuplicateApplicationError(
                f"{first.company} / {first.role} is already tracked (id {first.id})",
                existing_id=first.id,
            )
        if draft.url:
            same_posting = self._storage.find_by_url(draft.url)
            if same_posting:
                first = same_posting[0]
                raise DuplicateApplicationError(
                    f"this posting ({draft.url}) is already tracked as {first.company} / "
                    f"{first.role} (id {first.id})",
                    existing_id=first.id,
                )

    @localized
    def add_many(self, items: Sequence[Mapping[str, Any]]) -> ImportResult:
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
                    created = self.add(
                        item.to_new_application(), allow_duplicate=item.allow_duplicate
                    )
                except ValidationError as exc:
                    reason = format_validation_error(exc)
                    result.skipped.append(SkippedItem(index=index, reason=reason))
                except DuplicateApplicationError as exc:
                    result.skipped.append(
                        SkippedItem(index=index, reason=str(exc), duplicate_of=exc.existing_id)
                    )
                except TrackerError as exc:
                    result.skipped.append(SkippedItem(index=index, reason=str(exc)))
                else:
                    result.created.append(created)
        return result

    @localized
    def change_status(self, app_id: int, status: Status, note: str | None = None) -> Application:
        note_text = clean_note(note) if note and note.strip() else None
        with self._storage.atomic():
            current = self._storage.get(app_id)
            check_transition(app_id, current.status, status)
            now = self._ctx.now()
            sending = current.applied_on is None and status not in UNSENT_STATUSES
            applied_on = now.date() if sending else None
            updated = self._storage.set_status(app_id, status, now=now, applied_on=applied_on)
            updated = self._replan_follow_up(updated, now=now)
            if note_text:
                self._storage.add_note(app_id, note_text, now=now)
            return updated

    @localized
    def undo_status_change(
        self, app_id: int, *, expected: tuple[Status, Status] | None = None
    ) -> UndoResult:
        """Take back the latest status change, made by mistake.

        The change disappears from the history, as if it never happened, and the
        application returns to its previous status. Notes stay.

        ``expected``: the (from, to) of the change the caller means to undo. If the latest
        change is another one, made meanwhile by someone else, nothing is undone.
        """
        with self._storage.atomic():
            self._storage.get(app_id)  # raises NotFoundError for unknown ids
            last = self._storage.history(app_id)[-1]
            if last.from_status is None:
                raise NotAllowedError(
                    f"application {app_id} has no status change to undo; its status is the one "
                    "it was added with"
                )
            if expected is not None and expected != (last.from_status, last.to_status):
                want, got = (
                    f"{a.value} -> {b.value}"
                    for a, b in (expected, (last.from_status, last.to_status))
                )
                raise NotAllowedError(
                    f"the latest change of application {app_id} is now {got}, not {want}; "
                    "nothing was undone"
                )
            now = self._ctx.now()
            # Leaving the wishlist is what set the application date (a wishlist entry has none).
            self._storage.undo_last_change(
                app_id, clear_applied_on=last.from_status is Status.WISHLIST, now=now
            )
            restored = self._replan_follow_up(self._storage.get(app_id), now=now)
            return UndoResult(application=restored, undone=last)

    @localized
    def set_reply_date(self, app_id: int, replied_at: datetime) -> list[StatusChange]:
        """Record when the reply came for an application imported already answered.

        Such an application's history starts directly in its reply status, recorded at import
        time. This splits it into "applied" (on the application date) and the reply (at
        ``replied_at``), so analytics can measure how long the reply took. Returns the new
        history.
        """
        if replied_at.tzinfo is None:
            raise InvalidInputError("replied_at needs a timezone, e.g. 2026-12-14T08:00:00+02:00")
        now = self._ctx.now()
        with self._storage.atomic():
            app = self._storage.get(app_id)
            history = self._storage.history(app_id)
            first = history[0]
            imported_reply = first.from_status is None and first.to_status in RESPONDED_STATUSES
            if not imported_reply or app.applied_on is None:
                raise NotAllowedError(
                    f"application {app_id} did not start out answered, so its history already "
                    "shows when replies came"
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
            self._storage.split_first_change(
                app_id, first_status=Status.APPLIED, first_at=applied_at, second_at=replied_at
            )
            return self._storage.history(app_id)

    @localized
    def add_note(self, app_id: int, text: str) -> Note:
        return self._storage.add_note(app_id, clean_note(text), now=self._ctx.now())

    @localized
    def set_follow_up(self, app_id: int, on: date | None) -> Application:
        """Set or clear the follow-up date by hand: automatic planning leaves it alone."""
        with self._storage.atomic():
            current = self._storage.get(app_id)
            if on is not None and current.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {current.status.value}; a finished application "
                    "has nothing to follow up"
                )
            return self._storage.set_follow_up(app_id, on, now=self._ctx.now(), auto=False)

    @localized
    def plan_follow_up(self, app_id: int, on: date) -> Application:
        """Store an automatically planned follow-up date (the caller checked it is wanted)."""
        return self._storage.set_follow_up(app_id, on, now=self._ctx.now(), auto=True)

    @localized
    def set_posting_status(self, app_id: int, posting_status: PostingStatus) -> Application:
        return self._storage.set_posting_status(
            app_id, posting_status, checked_on=self._ctx.today(), now=self._ctx.now()
        )

    def _replan_follow_up(self, app: Application, *, now: datetime) -> Application:
        """Store the follow-up the application should have in its (new) status."""
        target, auto = reminders.follow_up_after_change(
            app, today=now.date(), days=self._ctx.follow_up_days
        )
        if (target, auto) == (app.follow_up_on, app.follow_up_auto):
            return app
        return self._storage.set_follow_up(app.id, target, now=now, auto=auto)

    # -- queries -------------------------------------------------------------------------

    @localized
    def get(self, app_id: int) -> Application:
        return self._storage.get(app_id)

    @localized
    def details(self, app_id: int) -> ApplicationDetails:
        app = self._storage.get(app_id)
        return ApplicationDetails(
            application=app,
            moves=allowed_moves(app.status),
            notes=self._storage.notes(app_id),
            history=self._storage.history(app_id),
            interviews=[self._ctx.localize(iv) for iv in self._storage.interviews(app_id=app_id)],
        )

    @localized
    def search(
        self,
        *,
        status: Status | None = None,
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[Application]:
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise InvalidInputError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
        return self._storage.search(
            statuses=[status] if status else None,
            company_key_contains=norm_key(company) if company else None,
            tag=norm_key(tag) if tag else None,
            posting_status=posting_status,
            limit=limit,
        )
