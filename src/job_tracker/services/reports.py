"""Reports: response analytics, the board of all applications, CSV exports. Read only."""

from datetime import date

from pydantic import BaseModel, Field

from ..domain import export, reminders
from ..domain.analytics import Analytics, Period, build_analytics
from ..domain.errors import InvalidInputError
from ..domain.models import Application, Interview, InterviewOutcome
from .context import ServiceContext


class BoardItem(BaseModel):
    application: Application
    last_activity: date = Field(
        description="Last recorded status change, or the application date if none since"
    )
    quiet_days: int = Field(description="Days since last_activity")
    next_interview: Interview | None = Field(description="The next scheduled interview, if any")


class Board(BaseModel):
    items: list[BoardItem] = Field(description="Every application, quietest first")


class CsvExport(BaseModel):
    files: dict[str, str] = Field(description="File name -> CSV text, named by today's date")


class ReportService:
    def __init__(self, ctx: ServiceContext) -> None:
        self._ctx = ctx
        self._storage = ctx.storage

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
        now = self._ctx.now()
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

    def board(self) -> Board:
        """Every application with how long it has been quiet and its next interview."""
        now = self._ctx.now()
        quiet = reminders.quiet_applications(
            self._storage.search(limit=None), self._storage.all_history(), now=now
        )
        upcoming: dict[int, Interview] = {}
        for interview in self._storage.interviews(start=now, outcomes=[InterviewOutcome.SCHEDULED]):
            upcoming.setdefault(interview.application_id, self._ctx.local(interview))
        return Board(
            items=[
                BoardItem(
                    application=q.application,
                    last_activity=q.last_activity,
                    quiet_days=q.quiet_days,
                    next_interview=upcoming.get(q.application.id),
                )
                for q in quiet
            ]
        )

    def export_csv(self) -> CsvExport:
        """Every application and interview as CSV text; saving it is the caller's job."""
        apps = sorted(self._storage.search(limit=None), key=lambda a: a.id)
        meetings = [self._ctx.local(iv) for iv in self._storage.interviews()]
        day = self._ctx.today().isoformat()
        return CsvExport(
            files={
                f"applications-{day}.csv": export.applications_csv(apps),
                f"interviews-{day}.csv": export.interviews_csv(meetings, apps),
            }
        )
