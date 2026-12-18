"""MCP server: a thin layer that exposes TrackerService as tools."""

import functools
import os
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ValidationError

from .analytics import Period
from .errors import TrackerError, format_validation_error
from .models import NewApplication, PostingStatus, Status
from .service import DEFAULT_FOLLOW_UP_DAYS, TrackerService
from .storage import Storage

INSTRUCTIONS = """\
Tracks the user's job applications in a local database.

Statuses: wishlist, applied, screening, interview, offer, rejected, ghosted, withdrawn.
rejected and withdrawn are final. Dates use YYYY-MM-DD. Company and role together identify
an application; adding the same pair twice is refused unless allow_duplicate is true.
To import a pasted list of applications, call add_applications once with all of them.
Sending an application or moving it forward plans a follow-up automatically.
For "what should I do today", call daily_summary.
"""


def _dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _tool_errors[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Turn expected failures into ToolError so the model sees the real reason.

    The MCP SDK hides the text of any other exception from the client on purpose.
    """

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except TrackerError as exc:
            raise ToolError(str(exc)) from exc
        except ValidationError as exc:
            raise ToolError(format_validation_error(exc)) from exc

    return wrapper


def build_server(service: TrackerService) -> MCPServer:
    server = MCPServer("job-tracker", instructions=INSTRUCTIONS)

    def tool[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
        """Register fn as an MCP tool with friendly error reporting."""
        return server.tool()(_tool_errors(fn))

    @tool
    def add_application(
        company: str,
        role: str,
        url: str | None = None,
        applied_on: date | None = None,
        status: Status | None = None,
        follow_up_on: date | None = None,
        tags: list[str] | None = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Add one application.

        Status defaults to applied when applied_on is given, otherwise wishlist.
        """
        new = NewApplication(
            company=company,
            role=role,
            url=url,
            applied_on=applied_on,
            status=status,
            follow_up_on=follow_up_on,
            tags=tags,
        )
        return _dump(service.add_application(new, allow_duplicate=allow_duplicate))

    @tool
    def add_applications(items: list[dict[str, Any]]) -> dict[str, Any]:
        """Add many applications at once, for example when importing a pasted list.

        Each item accepts the same fields as add_application. One bad item or duplicate does
        not stop the others: the result lists what was created and what was skipped, with the
        reason. If anything unexpected fails, nothing from the batch is stored.
        """
        result = service.add_applications(items)
        return {
            "created_count": len(result.created),
            "skipped": [{"index": i, "reason": reason} for i, reason in result.skipped],
            "created": [_dump(app) for app in result.created],
        }

    @tool
    def update_status(
        application_id: int, status: Status, note: str | None = None
    ) -> dict[str, Any]:
        """Change an application's status, optionally recording a note about why.

        Status only moves forward: wishlist -> applied -> screening -> interview -> offer,
        and any stage can skip ahead. rejected, ghosted and withdrawn take an application out
        of the process; ghosted is not final, a late reply moves it to screening or later. A
        wishlist entry must be applied before it can be rejected or ghosted. To fix a wrong
        change, call undo_status_change instead of moving backwards.
        """
        return _dump(service.change_status(application_id, status, note))

    @tool
    def undo_status_change(application_id: int) -> dict[str, Any]:
        """Take back the latest status change of an application, made by mistake.

        The change is removed from the history and the application returns to its previous
        status. Only the latest change can be undone; call again to undo the one before.
        Notes are kept.
        """
        app, undone = service.undo_status_change(application_id)
        return {"application": _dump(app), "undone": _dump(undone)}

    @tool
    def set_reply_date(application_id: int, replied_at: datetime) -> dict[str, Any]:
        """Record when the company replied, for an application added already answered.

        Use it for applications added straight into screening, interview, offer or rejected
        (for example from an imported list), so that reply timing appears in
        response_analytics. replied_at is an ISO 8601 moment with a timezone, such as the
        Date of the company's email. Applications whose replies were recorded with
        update_status are refused: their history already has the dates.
        """
        history = service.set_reply_date(application_id, replied_at)
        return {"application_id": application_id, "history": [_dump(h) for h in history]}

    @tool
    def add_note(application_id: int, text: str) -> dict[str, Any]:
        """Attach a free-text note to an application."""
        return _dump(service.add_note(application_id, text))

    @tool
    def get_application(application_id: int) -> dict[str, Any]:
        """Return one application with its notes and status history."""
        app, notes, history = service.details(application_id)
        return {
            "application": _dump(app),
            "notes": [_dump(n) for n in notes],
            "history": [_dump(h) for h in history],
        }

    @tool
    def list_applications(
        status: Status | None = None,
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List applications, newest first, at most `limit` (1-500).

        All filters are optional and combined with AND.
        """
        found = service.search(
            status=status, company=company, tag=tag, posting_status=posting_status, limit=limit
        )
        return [_dump(app) for app in found]

    @tool
    def set_follow_up(application_id: int, follow_up_on: date | None = None) -> dict[str, Any]:
        """Set the date to follow up on an application; omit the date to clear it.

        A date set here is kept when the status changes, until the application is rejected,
        withdrawn or ghosted; only automatically planned dates move. Rejected and withdrawn
        applications cannot get a follow-up date.
        """
        return _dump(service.set_follow_up(application_id, follow_up_on))

    @tool
    def set_posting_status(application_id: int, posting_status: PostingStatus) -> dict[str, Any]:
        """Record whether the job posting is open, closed or unknown, and stamp today as checked."""
        return _dump(service.set_posting_status(application_id, posting_status))

    @tool
    def follow_ups_due(within_days: int = 0) -> list[dict[str, Any]]:
        """Open applications whose follow-up date is today or earlier (or within N days)."""
        return [_dump(app) for app in service.follow_ups_due(within_days)]

    @tool
    def stale_applications(days: int = 14) -> list[dict[str, Any]]:
        """Applications still in applied or screening with no news for at least N days.

        No news means no status change since the application date or the last change.
        """
        return [_dump(app) for app in service.stale_applications(days)]

    @tool
    def daily_summary(quiet_days: int = 14) -> dict[str, Any]:
        """What needs attention today: follow-ups due (overdue included), conversations under
        way (screening, interview, offer) with days since the last news, and applications
        with no news for quiet_days or more, which may be ghosting.

        Pick quiet_days from the data when it helps: response_analytics shows how many days
        replies usually take.
        """
        return _dump(service.daily_summary(quiet_days))

    @tool
    def mark_ghosted(
        older_than_days: int = 14, application_ids: list[int] | None = None
    ) -> dict[str, Any]:
        """Mark applications with no news as ghosted, in two steps.

        Without application_ids it changes nothing and lists the candidates: applied,
        screening or interview with no news for older_than_days or more. Show them to the
        user, then call again with the ids they agreed to. Ids that are no longer candidates
        are skipped with a reason. Each marked application gets a note and loses its
        follow-up date; ghosted is not final, a late reply can still move it on.
        """
        if application_ids is None:
            candidates = service.ghost_candidates(older_than_days)
            return {"preview": True, "candidates": [_dump(q) for q in candidates]}
        result = service.mark_ghosted(application_ids, older_than_days)
        return {
            "preview": False,
            "marked": [_dump(app) for app in result.marked],
            "skipped": [{"id": i, "reason": reason} for i, reason in result.skipped],
        }

    @tool
    def response_analytics(
        applied_from: date | None = None,
        applied_to: date | None = None,
        period: Period = Period.WEEK,
    ) -> dict[str, Any]:
        """Where applications get replies and how fast, for sent applications.

        Reply, interview and offer counts broken down by job board, tag and week or month
        sent; days to the first reply; days spent in each status; how long open applications
        have been waiting. Optionally limited to applications sent within a date range.
        Every number comes with its sample size: treat groups of fewer than 5 applications as
        anecdotes, not trends.
        """
        return _dump(
            service.analytics(applied_from=applied_from, applied_to=applied_to, period=period)
        )

    @tool
    def funnel_stats() -> dict[str, Any]:
        """Counts per status plus how many applications got any reply."""
        return _dump(service.funnel_stats())

    return server


def default_db_path() -> Path:
    override = os.environ.get("JOB_TRACKER_DB")
    return Path(override) if override else Path.home() / ".job-tracker" / "tracker.db"


def follow_up_days_from_env() -> int | None:
    """JOB_TRACKER_FOLLOW_UP_DAYS: days until the automatic follow-up; 0 turns it off."""
    raw = os.environ.get("JOB_TRACKER_FOLLOW_UP_DAYS")
    if raw is None or not raw.strip():
        return DEFAULT_FOLLOW_UP_DAYS
    try:
        days = int(raw)
    except ValueError:
        raise SystemExit(
            f"JOB_TRACKER_FOLLOW_UP_DAYS must be a whole number, got {raw!r}"
        ) from None
    if days < 0:
        raise SystemExit("JOB_TRACKER_FOLLOW_UP_DAYS must not be negative")
    return days or None


def main() -> None:
    service = TrackerService(Storage(default_db_path()), follow_up_days=follow_up_days_from_env())
    build_server(service).run("stdio")


if __name__ == "__main__":
    main()
