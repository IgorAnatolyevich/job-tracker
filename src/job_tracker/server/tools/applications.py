"""Adding applications, moving them through the process, notes and dates."""

from datetime import date
from typing import Any

from ...domain.models import NewApplication, PostingStatus
from ...domain.statuses import Status
from ...services.applications import ApplicationService
from ...services.limits import DEFAULT_SEARCH_LIMIT
from .base import ToolSet, dump


class ApplicationTools(ToolSet):
    """Tools for applications one at a time: add, move, undo, notes, dates, search."""

    def __init__(self, applications: ApplicationService) -> None:
        self._applications = applications

    def add_application(
        self,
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
        return dump(self._applications.add(new, allow_duplicate=allow_duplicate))

    def update_status(
        self, application_id: int, status: Status, note: str | None = None
    ) -> dict[str, Any]:
        """Change an application's status, optionally recording a note about why.

        Status only moves forward: {process},
        and any stage can skip ahead. rejected, ghosted and withdrawn take an application out
        of the process; ghosted is not final, a late reply moves it to screening or later. A
        wishlist entry must be applied before it can be rejected or ghosted. To fix a wrong
        change, call undo_status_change instead of moving backwards.
        """
        return dump(self._applications.change_status(application_id, status, note))

    def undo_status_change(self, application_id: int) -> dict[str, Any]:
        """Take back the latest status change of an application, made by mistake.

        The change is removed from the history and the application returns to its previous
        status. Only the latest change can be undone; call again to undo the one before.
        Notes are kept.
        """
        return dump(self._applications.undo_status_change(application_id))

    def add_note(self, application_id: int, text: str) -> dict[str, Any]:
        """Attach a free-text note to an application."""
        return dump(self._applications.add_note(application_id, text))

    def get_application(self, application_id: int) -> dict[str, Any]:
        """Return one application with its notes, status history and self._interviews."""
        return dump(self._applications.details(application_id))

    def list_applications(
        self,
        status: Status | None = None,
        company: str | None = None,
        tag: str | None = None,
        posting_status: PostingStatus | None = None,
        limit: int = DEFAULT_SEARCH_LIMIT,
    ) -> list[dict[str, Any]]:
        """List applications, newest first, at most `limit` (1-{max_search_limit}).

        All filters are optional and combined with AND.
        """
        found = self._applications.search(
            status=status, company=company, tag=tag, posting_status=posting_status, limit=limit
        )
        return [dump(app) for app in found]

    def set_follow_up(
        self, application_id: int, follow_up_on: date | None = None
    ) -> dict[str, Any]:
        """Set the date to follow up on an application; omit the date to clear it.

        A date set here is kept when the status changes, until the application is rejected,
        withdrawn or ghosted; only automatically planned dates move. Rejected and withdrawn
        applications cannot get a follow-up date.
        """
        return dump(self._applications.set_follow_up(application_id, follow_up_on))

    def set_posting_status(
        self, application_id: int, posting_status: PostingStatus
    ) -> dict[str, Any]:
        """Record whether the job posting is open, closed or unknown, and stamp today as checked."""
        return dump(self._applications.set_posting_status(application_id, posting_status))
