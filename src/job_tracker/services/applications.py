"""Applications: adding one, the status lifecycle, notes and follow-up dates.

This service owns an application's status and follow-up date: other services change them
only through it, so every rule about them lives in one place. Each command that checks
something and then writes runs inside ``storage.atomic()``, so the check still holds at the
write, even with concurrent tool calls.
"""

from datetime import date, datetime

from pydantic import BaseModel, Field

from ..domain import reminders
from ..domain.applications import draft_application
from ..domain.errors import (
    DuplicateApplicationError,
    InvalidInputError,
    NotAllowedError,
)
from ..domain.models import (
    Application,
    ApplicationDraft,
    Interview,
    NewApplication,
    Note,
    PostingStatus,
    StatusChange,
    norm_key,
)
from ..domain.statuses import (
    TERMINAL_STATUSES,
    UNSENT_STATUSES,
    Status,
    allowed_moves,
    check_transition,
)
from .context import ServiceContext, localized
from .inputs import clean_note
from .limits import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT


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
            return self._storage.applications.add(draft, now=self._ctx.now())

    def _refuse_duplicates(self, draft: ApplicationDraft) -> None:
        existing = self._storage.applications.find_by_keys(draft.company_key, draft.role_key)
        if existing:
            first = existing[0]
            raise DuplicateApplicationError(
                f"{first.company} / {first.role} is already tracked (id {first.id})",
                existing_id=first.id,
            )
        if draft.url:
            same_posting = self._storage.applications.find_by_url(draft.url)
            if same_posting:
                first = same_posting[0]
                raise DuplicateApplicationError(
                    f"this posting ({draft.url}) is already tracked as {first.company} / "
                    f"{first.role} (id {first.id})",
                    existing_id=first.id,
                )

    @localized
    def change_status(self, app_id: int, status: Status, note: str | None = None) -> Application:
        note_text = clean_note(note) if note and note.strip() else None
        with self._storage.atomic():
            current = self._storage.applications.get(app_id)
            check_transition(app_id, current.status, status)
            now = self._ctx.now()
            sending = current.applied_on is None and status not in UNSENT_STATUSES
            applied_on = now.date() if sending else None
            updated = self._storage.applications.set_status(
                app_id, status, now=now, applied_on=applied_on
            )
            updated = self._replan_follow_up(updated, now=now)
            if note_text:
                self._storage.notes.add(app_id, note_text, now=now)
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
            self._storage.applications.get(app_id)  # raises NotFoundError for unknown ids
            last = self._storage.history.of(app_id)[-1]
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
            self._storage.applications.undo_last_change(
                app_id, clear_applied_on=last.from_status is Status.WISHLIST, now=now
            )
            restored = self._replan_follow_up(self._storage.applications.get(app_id), now=now)
            return UndoResult(application=restored, undone=last)

    @localized
    def add_note(self, app_id: int, text: str) -> Note:
        return self._storage.notes.add(app_id, clean_note(text), now=self._ctx.now())

    @localized
    def set_follow_up(self, app_id: int, on: date | None) -> Application:
        """Set or clear the follow-up date by hand: automatic planning leaves it alone."""
        with self._storage.atomic():
            current = self._storage.applications.get(app_id)
            if on is not None and current.status in TERMINAL_STATUSES:
                raise NotAllowedError(
                    f"application {app_id} is {current.status.value}; a finished application "
                    "has nothing to follow up"
                )
            return self._storage.applications.set_follow_up(
                app_id, on, now=self._ctx.now(), auto=False
            )

    @localized
    def plan_follow_up(self, app_id: int, on: date) -> Application:
        """Store an automatically planned follow-up date (the caller checked it is wanted)."""
        return self._storage.applications.set_follow_up(app_id, on, now=self._ctx.now(), auto=True)

    @localized
    def set_posting_status(self, app_id: int, posting_status: PostingStatus) -> Application:
        return self._storage.applications.set_posting_status(
            app_id, posting_status, checked_on=self._ctx.today(), now=self._ctx.now()
        )

    def _replan_follow_up(self, app: Application, *, now: datetime) -> Application:
        """Store the follow-up the application should have in its (new) status."""
        target, auto = reminders.follow_up_after_change(
            app, today=now.date(), days=self._ctx.follow_up_days
        )
        if (target, auto) == (app.follow_up_on, app.follow_up_auto):
            return app
        return self._storage.applications.set_follow_up(app.id, target, now=now, auto=auto)

    # -- queries -------------------------------------------------------------------------

    @localized
    def get(self, app_id: int) -> Application:
        return self._storage.applications.get(app_id)

    @localized
    def details(self, app_id: int) -> ApplicationDetails:
        app = self._storage.applications.get(app_id)
        return ApplicationDetails(
            application=app,
            moves=allowed_moves(app.status),
            notes=self._storage.notes.of(app_id),
            history=self._storage.history.of(app_id),
            interviews=[
                self._ctx.localize(iv) for iv in self._storage.interviews.find(app_id=app_id)
            ],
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
        return self._storage.applications.search(
            statuses=[status] if status else None,
            company_key_contains=norm_key(company) if company else None,
            tag=norm_key(tag) if tag else None,
            posting_status=posting_status,
            limit=limit,
        )
