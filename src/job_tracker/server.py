"""MCP server: a thin layer that exposes TrackerService as tools."""

import functools
import os
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from .errors import DuplicateApplicationError, TrackerError
from .models import NewApplication, PostingStatus, Status
from .service import TrackerService
from .storage import Storage

INSTRUCTIONS = """\
Tracks the user's job applications in a local database.

Statuses: wishlist, applied, screening, interview, offer, rejected, ghosted, withdrawn.
rejected and withdrawn are final. Dates use YYYY-MM-DD. Company and role together identify
an application; adding the same pair twice is refused unless allow_duplicate is true.
To import a pasted list of applications, call add_applications once with all of them.
"""


def _dump(model: Any) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _format_validation(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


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
            raise ToolError(_format_validation(exc)) from exc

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
            tags=tags or [],
        )
        return _dump(service.add_application(new, allow_duplicate=allow_duplicate))

    @tool
    def add_applications(items: list[dict[str, Any]]) -> dict[str, Any]:
        """Add many applications at once, for example when importing a pasted list.

        Each item accepts the same fields as add_application. One bad item does not stop the
        others: the result lists what was created and what was skipped, with the reason.
        """
        created: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            try:
                allow_duplicate = bool(item.get("allow_duplicate", False))
                fields = {k: v for k, v in item.items() if k != "allow_duplicate"}
                new = NewApplication.model_validate(fields)
                created.append(_dump(service.add_application(new, allow_duplicate=allow_duplicate)))
            except DuplicateApplicationError as exc:
                skipped.append({"index": index, "reason": str(exc)})
            except ValidationError as exc:
                skipped.append({"index": index, "reason": _format_validation(exc)})
        return {"created_count": len(created), "skipped": skipped, "created": created}

    @tool
    def update_status(
        application_id: int, status: Status, note: str | None = None
    ) -> dict[str, Any]:
        """Change an application's status, optionally recording a note about why."""
        return _dump(service.change_status(application_id, status, note))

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
        """List applications, newest first. All filters are optional and combined with AND."""
        found = service.search(
            status=status, company=company, tag=tag, posting_status=posting_status, limit=limit
        )
        return [_dump(app) for app in found]

    @tool
    def set_follow_up(application_id: int, follow_up_on: date | None = None) -> dict[str, Any]:
        """Set the date to follow up on an application; omit the date to clear it."""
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
        """Applications still in applied or screening with no change for at least N days."""
        return [_dump(app) for app in service.stale_applications(days)]

    @tool
    def funnel_stats() -> dict[str, Any]:
        """Counts per status plus how many applications got any reply."""
        return _dump(service.funnel_stats())

    return server


def default_db_path() -> Path:
    override = os.environ.get("JOB_TRACKER_DB")
    return Path(override) if override else Path.home() / ".job-tracker" / "tracker.db"


def main() -> None:
    service = TrackerService(Storage(default_db_path()))
    build_server(service).run("stdio")


if __name__ == "__main__":
    main()
