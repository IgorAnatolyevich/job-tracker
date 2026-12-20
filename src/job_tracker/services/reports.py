"""Reports: response analytics and CSV exports. Read only."""

from datetime import date

from pydantic import BaseModel, Field

from ..domain import export
from ..domain.analytics import Analytics, Period, build_analytics
from ..domain.errors import InvalidInputError
from .context import Service, localized


class CsvExport(BaseModel):
    """CSV texts by file name; saving them is the interface's job."""

    files: dict[str, str] = Field(description="File name -> CSV text, named by today's date")


class ReportService(Service):
    """Read-only reports: analytics and CSV export."""

    @localized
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
            self._storage.applications.search(limit=None),
            self._storage.history.all(),
            today=now.date(),
            tz=now.tzinfo,
            period=period,
            applied_from=applied_from,
            applied_to=applied_to,
            interviews=self._storage.interviews.find(),
        )

    @localized
    def export_csv(self) -> CsvExport:
        """Every application and interview as CSV text; saving it is the caller's job."""
        apps = sorted(self._storage.applications.search(limit=None), key=lambda a: a.id)
        # the text itself carries the times, so they go in local time
        meetings = [self._ctx.localize(meeting) for meeting in self._storage.interviews.find()]
        day = self._ctx.today().isoformat()
        return CsvExport(
            files={
                f"applications-{day}.csv": export.applications_csv(apps),
                f"interviews-{day}.csv": export.interviews_csv(meetings, apps),
            }
        )
