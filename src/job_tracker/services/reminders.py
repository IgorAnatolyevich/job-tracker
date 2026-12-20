"""Reminders: follow-ups due, applications going quiet, the daily summary and the board."""

from collections.abc import Sequence
from datetime import date, timedelta

from pydantic import BaseModel, Field

from ..domain import reminders
from ..domain.errors import InvalidInputError
from ..domain.models import Application, Interview
from ..domain.reminders import DEFAULT_QUIET_DAYS, Attention, QuietApplication
from ..domain.statuses import (
    ACTIVE_STATUSES,
    CLOSED_STATUSES,
    GHOSTABLE_STATUSES,
    OPEN_STATUSES,
    PROCESS,
    Status,
    allowed_moves,
)
from .applications import ApplicationService
from .context import Service, ServiceContext, localized
from .interviews import InterviewService, InterviewWithApplication


class SkippedId(BaseModel):
    """An id that was not marked ghosted, and why."""

    id: int
    reason: str


class GhostResult(BaseModel):
    """Which applications were marked ghosted and which were skipped."""

    marked: list[Application]
    skipped: list[SkippedId]


class DailySummary(BaseModel):
    """What needs attention today."""

    today: date
    interviews_soon: list[InterviewWithApplication] = Field(
        description="Scheduled interviews today and tomorrow, earliest first"
    )
    interviews_to_record: list[InterviewWithApplication] = Field(
        description="Interviews that are over but have no outcome yet: ask how they went"
    )
    follow_ups_due: list[Application] = Field(
        description="Open applications whose follow-up date is today or overdue"
    )
    active: list[QuietApplication] = Field(
        description="Screening, interview or offer: conversations under way, quietest first"
    )
    going_quiet: list[QuietApplication] = Field(
        description="Applied, screening or interview with no news for quiet_days or more; "
        "they may be ghosting"
    )
    waiting_for_reply: int = Field(description="Applications in 'applied'")
    quiet_days: int


class BoardItem(BaseModel):
    """One card of the board: an application, its silence and where it may go."""

    application: Application
    last_activity: date = Field(
        description="Last recorded status change, or the application date if none since"
    )
    quiet_days: int = Field(description="Days since last_activity")
    waiting: bool = Field(
        description="The next move is the company's and no meeting is booked: the quiet days "
        "are silence"
    )
    attention: Attention = Field(description="How much the silence calls for a look")
    next_interview: Interview | None = Field(
        description="The next scheduled meeting, or the one under way"
    )
    moves: list[Status] = Field(description="Statuses it may move to now")


class Board(BaseModel):
    """Every application laid out by status, with the thresholds of attention."""

    columns: list[Status] = Field(description="Statuses shown as columns, in process order")
    closed: list[Status] = Field(description="Statuses of applications out of the running")
    quiet_after: int = Field(description="Days of silence after which attention is 'quiet'")
    stale_after: int = Field(description="Days of silence after which attention is 'stale'")
    items: list[BoardItem] = Field(description="Every application, quietest first")


def _check_quiet_days(quiet_days: int) -> None:
    if quiet_days < 1:
        raise InvalidInputError("quiet_days must be at least 1")


class ReminderService(Service):
    """What needs attention: follow-ups, silence, ghosting, the day and the board."""

    def __init__(
        self,
        ctx: ServiceContext,
        applications: ApplicationService,
        interviews: InterviewService,
    ) -> None:
        super().__init__(ctx)
        self._applications = applications
        self._interviews = interviews

    @localized
    def follow_ups_due(self, within_days: int = 0) -> list[Application]:
        """Open applications whose follow-up date is today or earlier (or within N days)."""
        if within_days < 0:
            raise InvalidInputError("within_days must not be negative")
        horizon = self._ctx.today() + timedelta(days=within_days)
        return self._storage.applications.follow_ups_until(horizon, statuses=sorted(OPEN_STATUSES))

    @localized
    def ghost_candidates(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> list[QuietApplication]:
        """Applied, screening or interview with no news for at least ``quiet_days`` days."""
        _check_quiet_days(quiet_days)
        return self._quiet(GHOSTABLE_STATUSES, quiet_days)

    @localized
    def mark_ghosted(
        self, app_ids: Sequence[int], quiet_days: int = DEFAULT_QUIET_DAYS
    ) -> GhostResult:
        """Mark the given applications ghosted, if they are still quiet for ``quiet_days``.

        Ids that are no longer candidates (a reply came, a status changed) are skipped with a
        reason, so a list of candidates taken a while ago is safe to pass.
        """
        if not app_ids:
            raise InvalidInputError("no application ids given")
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
                marked.append(self._applications.change_status(app_id, Status.GHOSTED, note))
        return GhostResult(marked=marked, skipped=skipped)

    @localized
    def daily_summary(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> DailySummary:
        """What needs attention today."""
        _check_quiet_days(quiet_days)
        return DailySummary(
            today=self._ctx.today(),
            interviews_soon=self._interviews.upcoming(days=1),
            interviews_to_record=self._interviews.to_record(),
            follow_ups_due=self.follow_ups_due(),
            active=self._quiet(ACTIVE_STATUSES),
            going_quiet=self.ghost_candidates(quiet_days),
            waiting_for_reply=self._storage.applications.count(Status.APPLIED),
            quiet_days=quiet_days,
        )

    @localized
    def board(self) -> Board:
        """Every application with its silence, the attention it needs and where it may go."""
        quiet_after = reminders.quiet_threshold(self._ctx.follow_up_days)
        upcoming = self._interviews.next_by_application()
        items = [
            self._board_item(quiet, upcoming, quiet_after)
            for quiet in self._quiet(frozenset(Status))
        ]
        return Board(
            columns=list(PROCESS),
            closed=[s for s in Status if s in CLOSED_STATUSES],
            quiet_after=quiet_after,
            stale_after=DEFAULT_QUIET_DAYS,
            items=items,
        )

    def _board_item(
        self, quiet: QuietApplication, upcoming: dict[int, Interview], quiet_after: int
    ) -> BoardItem:
        status = quiet.application.status
        meeting = reminders.meeting_that_counts(status, upcoming.get(quiet.application.id))
        booked = meeting is not None
        return BoardItem(
            application=quiet.application,
            last_activity=quiet.last_activity,
            quiet_days=quiet.quiet_days,
            waiting=reminders.waiting_on_company(status, interview_booked=booked),
            attention=reminders.attention(
                status,
                quiet.quiet_days,
                interview_booked=booked,
                quiet_after=quiet_after,
                stale_after=DEFAULT_QUIET_DAYS,
            ),
            next_interview=meeting,
            moves=allowed_moves(status),
        )

    def _quiet(self, statuses: frozenset[Status], min_days: int = 0) -> list[QuietApplication]:
        """Applications in the given statuses, by days since their last news, quietest first."""
        return reminders.quiet_applications(
            self._storage.applications.search(statuses=sorted(statuses), limit=None),
            self._storage.history.all(),
            now=self._ctx.now(),
            min_days=min_days,
        )
