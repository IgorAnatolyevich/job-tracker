"""The services wired together, for an interface to use."""

from dataclasses import dataclass
from typing import Self

from ..domain.reminders import DEFAULT_FOLLOW_UP_DAYS
from ..storage import Storage
from .applications import ApplicationService
from .context import Clock, ServiceContext, local_now
from .imports import ImportService
from .interviews import InterviewService
from .reminders import ReminderService
from .reports import ReportService


@dataclass(frozen=True)
class Tracker:
    """Every service, sharing one context."""

    applications: ApplicationService
    imports: ImportService
    interviews: InterviewService
    reminders: ReminderService
    reports: ReportService

    @classmethod
    def create(
        cls,
        storage: Storage,
        clock: Clock = local_now,
        *,
        follow_up_days: int | None = DEFAULT_FOLLOW_UP_DAYS,
    ) -> Self:
        """``follow_up_days``: plan a follow-up this many days after an application is sent or
        moves forward. ``None`` or 0 turns automatic follow-ups off."""
        if follow_up_days is not None and follow_up_days < 0:
            raise ValueError("follow_up_days must not be negative")
        ctx = ServiceContext(storage, clock, follow_up_days or None)
        applications = ApplicationService(ctx)
        interviews = InterviewService(ctx, applications)
        return cls(
            applications=applications,
            imports=ImportService(ctx, applications),
            interviews=interviews,
            reminders=ReminderService(ctx, applications, interviews),
            reports=ReportService(ctx),
        )
