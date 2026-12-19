"""Reminders: follow-ups due, applications going quiet, the daily summary."""

from collections.abc import Sequence
from datetime import date, timedelta

from pydantic import BaseModel, Field

from ..domain import reminders
from ..domain.errors import InvalidInputError
from ..domain.models import Application
from ..domain.reminders import DEFAULT_QUIET_DAYS, QuietApplication
from ..domain.statuses import ACTIVE_STATUSES, GHOSTABLE_STATUSES, OPEN_STATUSES, Status
from .applications import ApplicationService
from .context import ServiceContext
from .interviews import InterviewService, InterviewWithApplication


class SkippedId(BaseModel):
    id: int
    reason: str


class GhostResult(BaseModel):
    marked: list[Application]
    skipped: list[SkippedId]


class DailySummary(BaseModel):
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


def _check_quiet_days(quiet_days: int) -> None:
    if quiet_days < 1:
        raise InvalidInputError("quiet_days must be at least 1")


class ReminderService:
    def __init__(
        self,
        ctx: ServiceContext,
        applications: ApplicationService,
        interviews: InterviewService,
    ) -> None:
        self._ctx = ctx
        self._storage = ctx.storage
        self._applications = applications
        self._interviews = interviews

    def follow_ups_due(self, within_days: int = 0) -> list[Application]:
        """Open applications whose follow-up date is today or earlier (or within N days)."""
        if within_days < 0:
            raise InvalidInputError("within_days must not be negative")
        horizon = self._ctx.today() + timedelta(days=within_days)
        return self._storage.search(
            statuses=sorted(OPEN_STATUSES), follow_up_on_or_before=horizon, limit=None
        )

    def ghost_candidates(self, quiet_days: int = DEFAULT_QUIET_DAYS) -> list[QuietApplication]:
        """Applied, screening or interview with no news for at least ``quiet_days`` days."""
        _check_quiet_days(quiet_days)
        return self._quiet(GHOSTABLE_STATUSES, quiet_days)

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
            waiting_for_reply=len(self._storage.search(statuses=[Status.APPLIED], limit=None)),
            quiet_days=quiet_days,
        )

    def _quiet(self, statuses: frozenset[Status], min_days: int = 0) -> list[QuietApplication]:
        """Applications in the given statuses, by days since their last news, quietest first."""
        return reminders.quiet_applications(
            self._storage.search(statuses=sorted(statuses), limit=None),
            self._storage.all_history(),
            now=self._ctx.now(),
            min_days=min_days,
        )
