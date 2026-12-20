"""Analytics and exports."""

from datetime import date
from pathlib import Path
from typing import Any

from ...domain.analytics import Period
from ...files import write_text_files
from ...services.reports import ReportService
from .base import ToolSet, dump


class ReportTools(ToolSet):
    """Tools for analytics and the CSV export."""

    def __init__(self, reports: ReportService, *, export_dir: Path) -> None:
        self._reports = reports
        self._export_dir = export_dir

    def response_analytics(
        self,
        applied_from: date | None = None,
        applied_to: date | None = None,
        period: Period = Period.WEEK,
    ) -> dict[str, Any]:
        """Where applications get replies and how fast, for sent applications.

        How many applications are in each status now, plus the wishlist size. Reply,
        interview and offer counts broken down by job board, tag and week or month sent;
        days to the first reply; days spent in each status; how long open applications have
        been waiting. Optionally limited to applications sent within a date range.
        Every number comes with its sample size: treat groups of fewer than 5 applications as
        anecdotes, not trends.
        """
        return dump(
            self._reports.analytics(applied_from=applied_from, applied_to=applied_to, period=period)
        )

    def export_csv(self) -> dict[str, Any]:
        """Save all applications and all interviews as CSV files that open in Excel or Google
        Sheets, and return where they are. Files are named by today's date in the exports
        folder next to the database; tell the user the paths."""
        paths = write_text_files(self._export_dir, self._reports.export_csv().files)
        return {"files": [str(p) for p in paths]}
